"""Rack admission, wire ordering, inventory and recovery on a disposable plate."""

import time
from copy import copy
from types import SimpleNamespace as NS
from unittest.mock import Mock

import pytest

import Machine_FreeRTOS as fw
from Controller import Controller
from ExecutionResumeStore import load_execution_resume
from Model import PrinterHead, StockSolution
from View import RackBox
from rack_transfer_helpers import (
    HOME, PARK, PICKUP, SEAT as SLOT, SEQUENCE, command_types_since, install_rack, rack_app,
    run_pickup_sequence, update_position, wire_rack_controller,
)
from test_regulator_motion_recovery import _terminal, _outcome, machine
from test_array_positioning import launch


class Trial:
    """Acknowledge real outbound frames and supply endpoints in retirement order."""

    def __init__(self, c, wire):
        self.c = c
        self.mm = c.model.machine_model
        self.b = b = c.machine
        self.s = wire
        self.r, self.head, self.ui = install_rack(c)
        assert self.r.verify_transfer_to_gripper(0)[0]
        self.click = RackBox.create_combined_button_callback(self.ui, 0)
        c.saved_target_authorizer = NS(authorize=lambda req: NS(allowed=True))
        self.positions = []
        self.wells = []
        self.last = 40
        self.pos = dict(HOME)
        wire_rack_controller(c, wire)
        b.homing_completed.connect(lambda: c.home_complete_handler())
        self.status(40)
        assert c._array_recovery_boundary()

    def status(self, seq, raw=None, **args):
        fields = dict(self.pos, __host_rx_monotonic_ns=time.monotonic_ns())
        fields.update(args)
        self.b.update_status(_terminal(raw, seq=seq, completed=seq, **fields))
        self.b.pump_send_queue()

    def waiting_return(self):
        self.r.transfer_to_gripper(0)
        self.pos = dict(PARK)
        self.mm.current_location = self.c.expected_location = "pause"
        self.c.expected_position = dict(PARK)
        self.status(40)

    def sequence(self):
        run_pickup_sequence(self.c)

    def step(self):
        b = self.b
        cmd = b.command_queue.queue[0]
        seq = cmd.command_number
        assert cmd.status in ("Sent", "Accepted") and cmd.frame in self.s.writes
        raw = None
        kind = cmd.command_type
        update_position(self.pos, cmd)
        if kind == 'DISPENSE':
            intent, = load_execution_resume(self.c.model.experiment_model.execution_resume_file_path).intents
            assert intent.command_seq32 == seq and cmd.param1 == 10
            self.wells.append(intent.well_id)
            raw = _outcome(seq=seq)
        if kind in ('OPEN_GRIPPER', 'CLOSE_GRIPPER', 'DISPENSE'):
            self.positions.append([seq, kind, dict(self.pos)])
        if cmd.status == 'Sent':
            b._on_queue_ack(seq, {'ack_result': 'accepted'})
        self.status(seq, raw)
        self.last = seq
        return kind

    def drain(self):
        for _ in range(50):
            if not self.b.command_queue.queue:
                break
            self.step()
        assert self.b.check_if_all_completed()
        self.status(self.last)

    def confirm_clear(self, retired, completed):
        self.b._on_clear_ack()
        self.b.update_status(_terminal(seq=retired, completed=completed, Last_retired=retired, **self.pos,
                             __host_rx_monotonic_ns = time.monotonic_ns()))
        self.b.pump_send_queue()


@pytest.fixture
def rig(launch, fake_serial_main, tmp_path):
    launch.machine_data_paths.metadata_root = tmp_path
    trial = Trial(launch, fake_serial_main)
    yield trial
    trial.b._gripper_idle_timer.stop()


@pytest.mark.parametrize("calibrated", [False, True])
def test_healthy(rig, calibrated):
    t = rig
    if calibrated:
        t.head.set_calibration_data(1, 0, 10, Mock(), Mock(), 1300)
    t.click()
    assert t.r.gripper_printer_head is None and t.r.expected_gripper_printer_head is t.head
    t.drain()
    assert t.r.gripper_printer_head is t.head and t.positions[-1][2] == SLOT
    assert t.c._array_recovery_boundary(), t.c._configuration_capture_readiness()
    t.c.print_array(evap_plate_dock_confirmed=True)
    assert t.c.get_array_run_state() == 'running', t.c.error_occurred_signal.calls
    t.drain()
    assert t.wells == ['A1', 'B1'] and t.c.get_array_run_state() == 'idle' and t.pos == PARK
    assert t.c.model.experiment_model.get_execution_plan_snapshot().state.value == 'completed'
    t.click()
    t.drain()
    assert t.r.slots[0].printer_head is t.head and not t.r.slots[0].locked
    assert t.r.gripper_printer_head is t.r.expected_gripper_printer_head is None
    assert t.positions[-2][2] == SLOT and t.pos == dict(SLOT, X=14000)
    assert t.head.current_volume == pytest.approx(19.8 if calibrated else 20.0)
    assert not t.c.error_occurred_signal.calls


@pytest.mark.parametrize("returning", [False, True], ids=["load", "unload"])
@pytest.mark.parametrize("during_preparation", [False, True], ids=["at_click", "before_publish"])
def test_partial_reader_frame_refuses_only_this_click(rig, returning, during_preparation, capsys, monkeypatch):
    from RackTransfer import RackTransfer
    from test_recovery_reader_boundaries import _connect_fake_reader, _status

    t = rig
    if returning:
        t.waiting_return()
    deliver = _connect_fake_reader(t.b)
    t.s = t.b.ser
    result = _outcome(seq=t.last)
    depth, position = (_status(result, chunk, receipt_field=b"", completed=t.last,
                               position=tuple(t.pos[axis] for axis in "XYZ")) for chunk in (0, 1))
    if during_preparation:
        assert deliver(depth) == 0 and t.b.rack_idle()
        prepare = RackTransfer.prepare

        def split_before_publish(transfer):
            prepare(transfer)
            t.s.append_inbound(position[:17])
            assert not t.b.reader._read_batch()

        with monkeypatch.context() as patch:
            patch.setattr(RackTransfer, "prepare", split_before_publish)
            t.click()
    else:
        assert deliver(depth + position[:17]) == 17
        t.click()
    assert not t.mm.is_busy() and not t.b.rack_idle()
    assert not t.s.writes and not t.b.command_queue.queue
    assert t.b._rack_transfer is None and not t.c.rack_recovery_required()
    assert (t.r.gripper_printer_head is t.head) == returning
    assert t.r.expected_gripper_printer_head is t.r.gripper_printer_head
    title, reason = t.c.error_occurred_signal.calls[-1]
    assert title == "Head Transfer Blocked" and "partial" in reason.lower()
    log = capsys.readouterr().out
    assert ("Unload" if returning else "Load") in log and "slot 1" in log
    assert "17" in log and reason in log
    assert reason in t.c.last_rack_refusal

    assert deliver(position[17:]) == 0
    assert t.b.rack_idle()
    t.b.pump_send_queue()
    assert not t.s.writes and not t.b.command_queue.queue
    t.click()
    assert t.s.writes, t.c.error_occurred_signal.calls
    t.drain()
    assert (t.r.gripper_printer_head is t.head) != returning


@pytest.mark.parametrize("block", ["busy", "stale"])
def test_rack_refusal_distinguishes_machine_and_status(rig, block, capsys):
    t = rig
    if block == "busy":
        t.mm.machine_free = False
    else:
        t.b._idle_dispense_at_ns = time.monotonic_ns() - t.b._mcu_response_timeout_ms * 1_000_000
    t.click()
    assert not t.s.writes and not t.b.command_queue.queue
    assert not t.c.rack_recovery_required()
    title, reason = t.c.error_occurred_signal.calls[-1]
    assert title == "Head Transfer Blocked" and block in reason.lower()
    assert reason in capsys.readouterr().out
    t.status(t.last)
    assert not t.s.writes and not t.b.command_queue.queue
    t.click()
    assert t.s.writes
    t.drain()
    assert t.r.gripper_printer_head is t.head


def test_failed_log_write_does_not_hide_refusal(rig, monkeypatch):
    import Controller as controller

    monkeypatch.setattr(controller, "print", Mock(side_effect=OSError("full")), raising=False)
    rig.mm.machine_free = False
    rig.click()
    assert not rig.s.writes and not rig.b.command_queue.queue
    assert "busy" in rig.c.error_occurred_signal.calls[-1][1]


def test_sequence_healthy(rig):
    t = rig
    t.sequence()
    t.drain()
    assert t.r.slots[0].printer_head is t.head and t.c.sequence_completed.emit.call_count == 1
    assert [p[2] for p in t.positions[1:3]] == [SLOT, SLOT]
    assert not t.c.error_occurred_signal.calls


def fault(t, mode, returning=False):
    b, c = t.b, t.c
    if mode == 'missing':
        t.r.slots[0].coordinates = None
        t.r.calibration_applied = False
    elif mode == 'obstacle':
        t.c.model.location_model.get_obstacles = lambda: [{'corner1': dict(SLOT), 'corner2': dict(SLOT)}]
    elif mode == 'deny':
        c.saved_target_authorizer = NS(authorize=lambda req: NS(
            allowed=False, reason_code='denied', message='test denied'))
    elif mode in ('entry', 'seat', 'withdraw', 'xy', 'z', 'camera'):
        x = {'entry': 8000 if returning else 14000, 'seat': 5000, 'withdraw': 14000 if returning else 8000,
           'xy': 1000, 'camera': 12000, 'z': None}[mode]
        original = b.add_command_to_queue

        def gate(kind, u, v, *a, **kw):
            if ((mode == 'z' and kind == 'ABSOLUTE_Z' and v == 500)
                or (kind == 'ABSOLUTE_XY' and u == x and (v == 5000 if mode not in ('xy', 'camera') else True))):
                return False
            return original(kind, u, v, *a, **kw)
        b.add_command_to_queue = gate
    elif mode in ('open', 'close'):
        setattr(b, mode + '_gripper', Mock(return_value=False))
    else:
        raise ValueError(mode)


def sent(t):
    return [x[2] for x in t.s.writes]


@pytest.mark.parametrize("direction", ["pickup", "return", "sequence"])
@pytest.mark.parametrize("case", ["missing", "deny", "obstacle", "entry", "seat", "withdraw", "open", "close"])
def test_no_partial_route(rig, direction, case):
    t = rig
    if direction == "return":
        t.waiting_return()
    origin = dict(t.pos)
    fault(t, case, direction == "return")
    if direction == "sequence":
        t.sequence()
        assert t.c.sequence_error.emit.call_count == 1
        t.c.sequence_completed.emit.assert_not_called()
    else:
        t.click()
        assert t.c.error_occurred_signal.calls
    t.b.pump_send_queue()
    assert not t.s.writes and not t.b.command_queue.queue
    assert t.b.command_queue.command_number == 40 and origin == t.c.expected_position
    assert t.r.expected_gripper_printer_head is t.r.gripper_printer_head
    assert (t.r.gripper_printer_head is t.head) == (direction == "return")


@pytest.mark.parametrize("failure", ["camera", "no_head", "build", "unhomed"])
def test_refuse_sequence(rig, failure):
    t = rig
    if failure == "no_head":
        t.r.update_slot_with_printer_head(0, None)
    if failure == "build":
        t.r.get_slot_coordinates = Mock(side_effect=RuntimeError("bad slot"))
    if failure == "camera":
        fault(t, failure)
    if failure == "unhomed":
        t.mm.reset_home_status()
    t.sequence()
    t.b.pump_send_queue()
    assert t.c.sequence_error.emit.call_count == 1
    t.c.sequence_completed.emit.assert_not_called()
    assert not t.s.writes and not t.b.command_queue.queue


def assert_held(t):
    assert t.c.rack_recovery_required()
    before = len(t.s.writes)
    t.click()
    t.sequence()
    t.c.print_array(evap_plate_dock_confirmed=True)
    t.b.pump_send_queue()
    assert len(t.s.writes) == before
    assert not t.wells


@pytest.mark.parametrize('order', ['before_ack', 'after_ack', 'interrupted'])
@pytest.mark.parametrize('direction', ['pickup', 'return'])
def test_clear_at_handoff(rig, direction, order):
    t = rig
    returning = direction == 'return'
    if returning:
        t.waiting_return()
    transfer = 'OPEN_GRIPPER' if returning else 'CLOSE_GRIPPER'
    t.click()
    while t.b.command_queue.queue[0].command_type != transfer:
        t.step()
    cmd = t.b.command_queue.queue[0]
    assert cmd.status == 'Sent'
    for q in t.b.command_queue.queue:
        assert q.status == 'Sent'
        t.b._on_queue_ack(q.command_number, {'ack_result': 'accepted'})
    end = t.b.command_queue.queue[-1].command_number
    if order == 'before_ack':
        t.step()
    assert t.c.pause_commands()
    assert t.c.clear_command_queue(confirmed=True)
    completed = cmd.command_number - int(order == 'interrupted')
    t.confirm_clear(end, completed)
    assert t.c.get_queue_clear_state()['state'] == 'idle'
    assert not t.b.command_queue.queue
    # The authoritative post-Clear completion/retirement counters include the last gripper command
    # only in the first two schedules. Repeat the report to test late callback handling.
    t.b.update_status(_terminal(seq=end, completed=completed, Last_retired=end,
                                **t.pos, __host_rx_monotonic_ns=time.monotonic_ns()))
    assert (t.r.gripper_printer_head is t.head) == (returning != (order == 'before_ack'))

    assert_held(t)


@pytest.mark.parametrize('state', ['pending', 'uncertain'])
def test_entry_at_clear(rig, state, capsys):
    t = rig
    assert t.c.clear_command_queue(confirmed=True)
    t.b._on_clear_ack()
    if state == 'uncertain':
        t.b._wait_for_clear_status_deadline = 0
        t.status(40, cmd_depth=1)
    assert t.c.get_queue_clear_state()['state'] == state
    prior = len(t.s.writes)
    t.click()
    assert len(t.s.writes) == prior and not t.b.command_queue.queue
    assert t.c.error_occurred_signal.calls[-1][0] == 'Head Transfer Blocked'
    assert t.c.error_occurred_signal.calls[-1][1] in capsys.readouterr().out
    t.sequence()
    assert len(t.s.writes) == prior

    assert not t.b.command_queue.queue
    t.c.sequence_completed.emit.assert_not_called()
    assert t.c.sequence_error.emit.call_count == 1
    if state == 'pending':
        t.status(40)
    assert len(t.s.writes) == prior


@pytest.mark.parametrize('interruption', ['clear_pending', 'clear_done', 'disconnect', 'pause', 'dismiss', 'escape', 'ok'])
def test_interrupted_gripper_dialog(rig, interruption, qapp):
    import View
    t = rig
    t.b._gripper_ack_required = True
    # Real MainWindow handler and modal confirmation. Substitute only the parent widget.
    w = View.QtWidgets.QWidget()
    w.controller = t.c
    seen = []
    displayed = []
    t.c.rack_transfer_changed = NS(emit=lambda: displayed.append(t.c.get_rack_status()))

    def inject():
        dialog = qapp.activeModalWidget()
        assert isinstance(dialog, View.QMessageBox)
        status_at_prompt = displayed[-1] if displayed else None
        if interruption.startswith('clear'):
            assert t.c.clear_command_queue(confirmed=True)
            t.b._on_clear_ack()
            if interruption == 'clear_done':
                t.status(41)
        if interruption == 'disconnect':
            t.b._clear_transport_after_unclean_serial_loss()
            t.c.update_machine_connection_status(False)
        if interruption == 'pause':
            assert t.c.pause_commands()
        if interruption == 'dismiss':
            dialog.reject()
        elif interruption == 'escape':
            from PySide6.QtTest import QTest
            QTest.keyClick(dialog, View.QtCore.Qt.Key_Escape)
            if dialog.isVisible():
                dialog.reject()
        else:
            dialog.button(View.QMessageBox.Ok).click()
        seen.append(status_at_prompt)

    def prompt(action):
        View.QtCore.QTimer.singleShot(0, inject)
        View.MainWindow.on_require_gripper_confirmation(w, action)
    t.b.require_gripper_confirmation.connect(prompt)
    t.click()
    w.deleteLater()
    assert seen == [{"state": "loading", "slot": 1}]

    if interruption == 'ok':
        t.drain()
        assert t.r.gripper_printer_head is t.head
        return
    if t.b._pending_clear_request:
        if not t.b._waiting_for_post_clear_status:
            t.b._on_clear_ack()
        t.status(41)
    assert_held(t)
    assert not t.r.gripper_printer_head
    assert fw.CMD_MAP["CLOSE_GRIPPER"] not in sent(t)


def test_rack_start_notification_can_interrupt_before_dispatch(rig, monkeypatch):
    t = rig
    pump = Mock(wraps=t.b.send_next_command)
    monkeypatch.setattr(t.b, "send_next_command", pump)

    def interrupt():
        if t.c.get_rack_status()["state"] == "loading":
            t.b._rack_transfer.abort("Interrupted during rack refresh")

    t.c.rack_transfer_changed = NS(emit=interrupt)
    assert not t.c.pick_up_printer_head(0)
    pump.assert_not_called()
    assert not t.s.writes
    assert t.c._rack_storage().path.is_file()
    assert_held(t)


@pytest.mark.parametrize('direction', ['pickup', 'return'])
def test_load_never_implicitly_resumes(rig, direction):
    t = rig
    if direction == 'return':
        t.waiting_return()
    assert t.c.pause_commands()
    original = t.s.write

    def fail(frame):
        if frame[2] == fw.CMD_MAP['RESUME']:
            raise OSError("simulated write refusal")
        return original(frame)
    t.s.write = fail
    t.click()
    assert t.c.resume_commands() is False
    assert t.mm.paused and not t.b.command_queue.queue
    assert sent(t) == [fw.CMD_MAP['PAUSE']]
    t.s.write = original
    assert t.c.resume_commands()
    t.status(40)
    assert sent(t) == [fw.CMD_MAP['PAUSE'], fw.CMD_MAP['RESUME']]


def test_changed_identity(rig):
    t = rig
    alt = PrinterHead(StockSolution("other", "Different", 2, 'x'))
    alt.printer_head_id = 'other-head'
    t.r.update_slot_with_printer_head(1, alt)
    t.ui.model.printer_head_manager = NS(get_unassigned_printer_heads=lambda: [])
    t.click()
    while t.b.command_queue.queue[0].command_type != 'CLOSE_GRIPPER':
        t.step()
    assert not t.r.slots[0].locked
    combo = NS(currentText=lambda: 'Slot 2: ' + alt.get_display_stock_name())
    RackBox.create_swap_callback(t.ui, 0, combo)()
    t.click()  # Attempt to confirm the replacement
    assert t.r.slots[0].confirmed
    t.drain()

    assert t.r.gripper_printer_head is t.head


def test_queue_while_active(rig):
    t = rig
    # Non-empty queue is blocked for manual and delayed-sequence start.
    wait = t.b.wait_ms(100)
    t.click()
    t.sequence()
    assert list(t.b.command_queue.queue) == [wait]
    assert t.c.sequence_error.emit.call_count == 1


def test_calibration_cleanup_return(rig):
    t = rig
    chip = PrinterHead(None, calibration_chip=True)
    chip.printer_head_id = 'calibration'
    t.r.update_slot_with_printer_head(0, chip)
    t.r.confirm_slot(0)
    t.waiting_return()
    for fn in ('_rack_calibration_cleanup_chip_ready', '_rack_calibration_gripper_printer_head',
               '_resolve_manual_rack_calibration_origin_slot', '_is_rack_calibration_chip'):
        setattr(t.ui, fn, getattr(RackBox, fn).__get__(t.ui))
    t.ui._rack_calibration_cleanup_failure = Mock(return_value=False)
    fault(t, 'open', True)
    accepted = RackBox._drop_off_manual_rack_calibration_chip(t.ui, 0)
    t.drain()

    assert accepted is False and t.r.gripper_printer_head is chip
    assert not t.s.writes


def test_real_bounds_on_outer_approach(rig):
    t = rig
    # Slot is within the synthetic envelope, +9000 approach lies beyond it.
    t.r.slots[0].assign_coordinates(13000, 5000, 8000)
    t.click()
    t.drain()
    assert any(e[0] == 'Motion Endpoint Rejected' for e in t.c.error_occurred_signal.calls)

    assert not t.s.writes


def test_repeated_status_no_duplicate(rig):
    t = rig
    history = []
    t.r.gripper_updated.connect(lambda: history.append(t.r.gripper_printer_head))
    t.click()
    t.drain()
    count = len(t.s.writes)
    t.status(t.last)
    t.status(t.last)
    assert history == [t.head] and len(t.s.writes) == count


@pytest.mark.parametrize("depth_first", [True, False])
def test_reader_releases_only_after_fresh_post_drain_position(rig, depth_first):
    from test_recovery_reader_boundaries import _connect_fake_reader, _status

    t = rig
    feed = _connect_fake_reader(t.b)

    def report(seq, chunk):
        return _status(_outcome(seq=seq), chunk, receipt_field=b"", completed=seq,
                       position=(t.pos["X"], t.pos["Y"], t.pos["Z"]))

    try:
        feed(report(40, 0))
        t.sequence()
        assert t.b.command_queue.queue
        while t.b.command_queue.queue:
            cmd = t.b.command_queue.queue[0]
            assert cmd.status in ("Sent", "Accepted")
            if cmd.command_type == "ABSOLUTE_XY":
                t.pos.update(X=cmd.param1, Y=cmd.param2)
            elif cmd.command_type == "ABSOLUTE_Z":
                t.pos.update(Z=cmd.param2)
            seq = cmd.command_number
            feed(report(seq, 0 if depth_first else 1))
        t.c.sequence_completed.emit.assert_not_called()
        assert t.c._rack_storage().path.exists()
        # An unfinished next frame still belongs to the same delivery burst.
        assert feed(report(seq, 0) + report(seq, 1)[:17]) == 17
        t.c.sequence_completed.emit.assert_not_called()
        feed(report(seq, 1)[17:])
        t.c.sequence_completed.emit.assert_called_once_with(SEQUENCE)
        assert not t.c._rack_storage().path.exists()
    finally:
        t.b._cancel_pending_acks()


def test_ordinary_calibration_return(rig):
    t = rig
    chip = PrinterHead(None, calibration_chip=True)
    t.r.update_slot_with_printer_head(0, chip)
    assert t.r.manual_load_calibration_chip_to_gripper(chip, 0)[0]
    assert t.c.drop_off_printer_head(0, manual=True)
    t.drain()
    assert t.r.slots[0].printer_head is chip
    assert not t.r.gripper_printer_head and not t.c.rack_recovery_required()


def test_sequence_paused_during_prompt_cannot_later_release_on_resume(rig):
    t = rig
    t.b._gripper_ack_required = True
    prompt = []

    def interrupt(action):
        transfer = t.b._rack_transfer
        prompt.append((transfer, transfer.prompt))
        assert t.c.pause_commands()

    t.b.require_gripper_confirmation.connect(interrupt)
    t.sequence()
    op, cmd = prompt[0]
    op.confirm(cmd, True)
    assert_held(t)
    assert t.b._pending_clear_request is not None
    t.confirm_clear(41, 41)
    count = len(t.s.writes)
    op.confirm(cmd, True)
    t.status(41)
    assert len(t.s.writes) == count
    t.c.sequence_completed.emit.assert_not_called()


def test_status_before_confirmation_does_not_grant_handoff(rig):
    t = rig
    t.waiting_return()
    t.b._gripper_ack_required = True

    def prompt(action):
        op = t.b._rack_transfer
        while t.step() != "OPEN_GRIPPER":
            pass
        assert t.r.gripper_printer_head is t.head
        op.confirm(op.prompt, True)

    t.b.require_gripper_confirmation.connect(prompt)
    t.click()
    t.drain()
    assert t.r.gripper_printer_head is None and t.r.slots[0].printer_head is t.head
    assert not t.c.rack_recovery_required()


def test_admitted_pause_needs_explicit_release_and_no_replay(rig):
    t = rig
    t.click()
    assert t.c.pause_commands()
    count = len(t.s.writes)
    t.step()
    assert len(t.s.writes) == count
    assert t.c.resume_commands()
    t.b.pump_send_queue()
    assert len(t.s.writes) == count + 1
    t.status(t.last)
    t.drain()
    assert sent(t).count(fw.CMD_MAP["CLOSE_GRIPPER"]) == 1
    assert t.r.gripper_printer_head is t.head
    assert not t.c.rack_recovery_required()


@pytest.mark.parametrize("sequence", [False, True])
@pytest.mark.parametrize("mode", ["raise", "refuse", "lost_clear"])
def test_failed_write_after_prefix_cannot_leak(rig, mode, sequence):
    t = rig
    original = t.b.send_command_to_board
    write = t.s.write

    def fail(frame):
        if frame[2] == fw.CMD_MAP["ABSOLUTE_XY"] or (mode == "lost_clear" and frame[2] == fw.CLEAR_QUEUE):
            raise OSError("injected write failure")
        return write(frame)

    if mode == "refuse":
        t.b.send_command_to_board = lambda cmd: cmd.command_type != "ABSOLUTE_XY" and original(cmd)
    else:
        t.s.write = fail
    if sequence:
        t.sequence()
        t.c.sequence_completed.emit.assert_not_called()
        t.c.sequence_error.emit.assert_called_once()
    else:
        assert t.c.pick_up_printer_head(0, manual=True) is False
    assert sent(t)[:2] == [fw.CMD_MAP["OPEN_GRIPPER"], fw.CMD_MAP["PAUSE"]]
    assert all(getattr(cmd, "rack_attempted", False) for cmd in t.b.command_queue.queue)
    if mode == "lost_clear":
        assert t.c.get_queue_clear_state()["state"] == "uncertain"
    else:
        assert sent(t)[-1] == fw.CLEAR_QUEUE
        t.confirm_clear(41, 41)
    t.s.write = write
    t.b.send_command_to_board = original
    assert_held(t)
    assert t.b.open_gripper() is False
    assert t.c.home_machine() is False
    assert not t.b.print_droplets(10)
    assert fw.CMD_MAP["CLOSE_GRIPPER"] not in sent(t)
    assert not t.r.gripper_printer_head


@pytest.mark.parametrize("event", ["clear", "loss", "session", "fault"])
def test_stale_completion_cannot_transfer(rig, event):
    t = rig
    t.sequence()
    while t.b.command_queue.queue[0].command_type != "CLOSE_GRIPPER":
        t.step()
    cmd = t.b.command_queue.queue[0]
    late = cmd.handler
    if event == "clear":
        assert t.c.clear_command_queue(confirmed=True)
        t.confirm_clear(cmd.command_number, cmd.command_number)
    elif event == "loss":
        t.b._clear_transport_after_unclean_serial_loss()
        t.c.update_machine_connection_status(False)
    elif event == "fault":
        t.b._handle_transport_fault("synthetic failure")
    else:
        t.b._invalidate_regulator_session()
    cmd.status = "Completed"
    late()
    assert t.r.gripper_printer_head is None and t.r.slots[0].printer_head is t.head
    t.c.sequence_completed.emit.assert_not_called()
    t.c.sequence_error.emit.assert_called_once()
    assert_held(t)


def test_reserve_before_transmission_and_release_after_withdrawal(rig):
    t = rig
    record = t.c._rack_storage().path
    write = t.s.write

    def check(frame):
        assert record.read_bytes()
        return write(frame)

    t.s.write = check
    assert t.c.get_rack_status() == {"state": "empty"}
    t.click()
    assert t.c.get_rack_status() == {"state": "loading", "slot": 1}
    while t.step() != "CLOSE_GRIPPER":
        pass
    assert t.r.gripper_printer_head is t.head
    assert t.c.get_rack_status() == {"state": "loading", "slot": 1}
    assert record.exists()
    before = len(t.s.writes)
    t.c.print_array(evap_plate_dock_confirmed=True)
    assert len(t.s.writes) == before
    t.step()
    assert record.exists()
    t.status(t.last)
    assert not record.exists()
    status = t.c.get_rack_status()
    assert status["state"] == "loaded" and status["slot"] == 1
    assert status["stock"] == t.head.get_display_stock_name(new_line=True)
    assert status["volume_uL"] == t.head.get_current_volume()
    t.click()
    while t.step() != "OPEN_GRIPPER":
        pass
    assert t.r.gripper_printer_head is None
    assert t.c.get_rack_status() == {"state": "unloading", "slot": 1}
    t.drain()
    assert t.c.get_rack_status() == {"state": "empty"}


@pytest.mark.parametrize("outcome", ["wrong_position", "release_failure"])
def test_no_success_after_unverified_withdrawal(rig, outcome, monkeypatch):
    t = rig
    t.sequence()
    while t.b.command_queue.queue:
        t.step()
    if outcome == "wrong_position":
        t.pos["X"] -= 500
    else:
        monkeypatch.setattr(t.c._rack_storage(), "release", Mock(side_effect=OSError("busy")))
    t.status(t.last)
    t.c.sequence_error.emit.assert_called_once()
    t.c.sequence_completed.emit.assert_not_called()
    assert_held(t)


@pytest.mark.parametrize("event", ["busy", "stale", "slot", "clear", "disconnect", "normal"])
def test_countdown_revalidates_original_request(rig, event):
    t = rig
    t.c.start_preprogrammed_sequence(SEQUENCE, delay_s=5, slot=1)
    assert t.c._seq_state == "countdown"
    assert t.b.close_gripper() is False and not t.b.command_queue.queue
    if event == "slot":
        t.r.update_slot_with_printer_head(0, PrinterHead(StockSolution("alt", "Other", 2, "x")))
        t.r.confirm_slot(0)
    elif event == "busy":
        t.mm.machine_free = False
    elif event == "stale":
        t.b._idle_dispense_at_ns = 0
    elif event == "clear":
        assert t.c.clear_command_queue(confirmed=True)
        t.confirm_clear(40, 40)
    elif event == "disconnect":
        t.c.update_machine_connection_status(False)
    if t.c._seq_state == "countdown":
        t.c._begin_sequence()
    if event == "normal":
        t.drain()
        t.c.sequence_completed.emit.assert_called_once_with(SEQUENCE)
    else:
        t.c.sequence_completed.emit.assert_not_called()
        assert t.c._seq_state == "idle"
        assert not t.b.command_queue.queue
        assert sent(t) == ([fw.CLEAR_QUEUE] if event == "clear" else [])
    assert not t.b._rack_countdown


def test_nested_request_cannot_inject_into_private_build(rig):
    t = rig
    foreign = []

    def nested(req):
        foreign.append(t.b.close_gripper())
        foreign.append(t.b.set_absolute_XY(500, 500))
        return NS(allowed=True)

    t.c.saved_target_authorizer = NS(authorize=nested)
    t.click()
    t.drain()
    assert foreign and all(result is False for result in foreign)
    assert [p[1] for p in t.positions] == ["OPEN_GRIPPER", "CLOSE_GRIPPER"]
    assert t.r.gripper_printer_head is t.head


def test_marker_creation_failure_sends_nothing(rig, monkeypatch):
    t = rig
    with monkeypatch.context() as override:
        override.setattr("RackTransfer.os.fsync", Mock(side_effect=OSError("disk full")))
        assert not t.c.pick_up_printer_head(0)
        t.click()
        t.sequence()
        t.c.print_array(evap_plate_dock_confirmed=True)
        t.b.pump_send_queue()
    assert not t.s.writes and not t.b.command_queue.queue
    assert not t.c.rack_recovery_required() and not t.c._rack_storage().path.exists()
    assert t.r.gripper_printer_head is None and t.r.slots[0].printer_head is t.head
    assert t.b.command_queue.command_number == 40
    t.status(40)
    assert not t.s.writes
    assert t.c.pick_up_printer_head(0)
    t.drain()
    assert t.r.gripper_printer_head is t.head and not t.wells


def test_published_record_with_sync_failure_is_reviewable_without_restart(rig, monkeypatch):
    t = rig
    with monkeypatch.context() as override:
        override.setattr(t.c._rack_storage(), "_sync_directory", Mock(side_effect=OSError("disk full")))
        assert not t.c.pick_up_printer_head(0)
    assert not t.s.writes and not t.b.command_queue.queue
    assert_held(t)
    assert t.c.review_rack_transfer(lambda *args: "empty")
    assert t.c.home_machine()
    t.drain()
    assert not t.c.rack_recovery_required() and t.mm.motors_are_homed()


@pytest.mark.parametrize("case", ["missing_root", "stale_origin", "altered_head", "cancelled_countdown"])
def test_recheck_before_publication(rig, case):
    t = rig
    if case == "missing_root":
        del t.c.machine_data_paths.metadata_root
    elif case == "cancelled_countdown":
        t.c.start_preprogrammed_sequence(SEQUENCE, delay_s=5, slot=1)
        t.c.cancel_preprogrammed_sequence()
        assert not t.b._rack_countdown
    else:
        def changed(req):
            if case == "stale_origin":
                t.mm.update_reported_position(dict(HOME, X=505))
            else:
                t.head.printer_head_id = "changed"
            return NS(allowed=True)

        t.c.saved_target_authorizer = NS(authorize=changed)
    if case != "cancelled_countdown":
        assert not t.c.pick_up_printer_head(0)
    t.b.pump_send_queue()
    assert not t.s.writes and not t.b.command_queue.queue
    assert not t.r.expected_gripper_printer_head


def test_unexpected_cancellation_blocks_batch_completion(rig):
    t = rig
    t.sequence()
    first = t.b.command_queue.queue[0]
    t.b.update_status(_terminal(seq=first.command_number, completed=40,
                                Last_retired=first.command_number, **t.pos))
    assert t.b._pending_clear_request and sent(t)[-1] == fw.CLEAR_QUEUE
    t.c.sequence_completed.emit.assert_not_called()
    t.c.sequence_error.emit.assert_called_once()
    assert_held(t)


@pytest.mark.parametrize("handoff", [False, True])
def test_explicit_review_and_new_home_required_after_clear(rig, handoff):
    t = rig
    t.click()
    while t.b.command_queue.queue[0].command_type != "CLOSE_GRIPPER":
        t.step()
    if handoff:
        t.step()
    assert t.c.clear_command_queue(confirmed=True)
    t.confirm_clear(46, 45)
    t.c.update_expected_with_current()
    assert_held(t)
    marker = t.c._rack_storage().path
    requests = []

    def confirm(slot, head):
        requests.append((slot, head))
        return True

    assert not t.c.review_rack_transfer(lambda *args: False)
    assert marker.exists()
    count = len(t.s.writes)
    assert t.c.review_rack_transfer(confirm)
    assert requests == [(1, t.head.printer_head_id)]
    assert marker.exists()
    assert not t.mm.motors_are_homed()
    t.click()
    assert len(t.s.writes) == count
    assert t.c.home_machine()
    t.drain()
    assert not marker.exists()
    count = len(t.s.writes)
    assert not t.r.slots[0].confirmed and t.r.slots[0].printer_head is t.head
    assert not t.r.gripper_printer_head
    t.click()  # Confirm slot only.
    assert t.r.slots[0].confirmed and len(t.s.writes) == count
    t.status(t.last)  # fresh position in the new Home epoch
    t.click()
    t.drain()
    assert t.r.gripper_printer_head is t.head


def test_fresh_controller_loads_hold_from_machine_directory(rig):
    t = rig
    t.click()
    marker = t.c._rack_storage().path
    assert marker.is_file()
    # Start a new controller with no transfer, inventory or queue objects from the old one.
    ctrl = Controller.__new__(Controller)
    ctrl.machine_data_paths = t.c.machine_data_paths
    ctrl.machine = NS()
    ctrl.error_occurred_signal = t.c.error_occurred_signal
    assert ctrl.rack_recovery_required() and ctrl.machine._rack_blocked
    assert ctrl.get_rack_status() == {"state": "inspection_required"}
    ctrl.print_array()
    assert ctrl.error_occurred_signal.calls[-1][0] == "Head Transfer Blocked"
    assert marker.is_file()


def test_same_slot_and_new_controller_recovery_after_restart(rig):
    t = rig
    from RackTransfer import RackHold

    marker = RackHold(t.c.machine_data_paths)
    marker.reserve(0, t.head, session=122)
    assert t.c.rack_recovery_required()
    assert_held(t)
    assert t.b.set_absolute_X(400) is False
    assert t.c.review_rack_transfer(lambda slot, head: slot == 1 and head == t.head.printer_head_id)
    assert not t.s.writes
    assert not t.mm.motors_are_homed()
    assert RackHold(t.c.machine_data_paths).token is not None
    assert t.c.home_machine()
    t.drain()
    assert not t.r.slots[0].confirmed
    assert RackHold(t.c.machine_data_paths).token is None


def interrupted(t):
    from RackTransfer import RackHold
    marker = RackHold(t.c.machine_data_paths)
    marker.reserve(0, t.head, session=122)
    assert t.c.rack_recovery_required()
    return marker.path


def interrupt_live_pickup(t, handoff=True):
    t.click()
    while t.b.command_queue.queue[0].command_type != "CLOSE_GRIPPER":
        t.step()
    if handoff:
        t.step()
    assert t.c.pause_commands() and t.c.clear_command_queue(confirmed=True)
    t.confirm_clear(46, 45 if handoff else 44)
    t.c.update_expected_with_current()
    assert t.c.rack_recovery_required() and t.pos == SLOT
    return t.c._rack_storage().path


def inspected_home(t):
    before = len(t.s.writes)
    assert t.c.review_rack_transfer(lambda *args: "loaded"), t.c.error_occurred_signal.calls
    assert len(t.s.writes) == before
    assert t.c.home_machine()
    assert [cmd.command_type for cmd in t.b.command_queue.queue] == ["HOME_Z", "HOME_XY", "HOME_PR_BOTH"]
    t.drain()
    t.status(t.last)
    assert t.mm.motors_are_homed() and len(t.s.writes) == before + 3
    assert t.mm.get_current_position_dict_capital() == t.c.expected_position == HOME


def return_only(t, marker):
    before = len(t.s.writes)
    t.c.print_array(evap_plate_dock_confirmed=True)
    t.drain()
    assert not t.wells and len(t.s.writes) == before
    assert marker.exists() and t.c.rack_recovery_required()
    assert not t.c.return_reviewed_head(lambda *args: False)
    assert len(t.s.writes) == before
    assert t.c.return_reviewed_head(lambda slot, head: slot == 1 and head == t.head.printer_head_id), (
        t.c.error_occurred_signal.calls)
    t.drain()
    assert not marker.exists() and not t.c.rack_recovery_required()
    assert t.positions[-2][1:] == ["OPEN_GRIPPER", SLOT]
    assert t.positions[-1][1:] == ["CLOSE_GRIPPER", dict(SLOT, X=14000)]
    assert t.r.gripper_printer_head is t.r.expected_gripper_printer_head is None
    assert not any(s.confirmed for s in t.r.slots)


def test_real_saved_plan_reloaded_head_is_return_only(rig, experiment_model_factory, qapp, test_profile, tmp_path):
    from test_authoritative_execution_load import _attach_test_rack
    from tests.fakes import FakeSerialMain

    old = rig
    old.head.set_absolute_volume(7.)
    marker = interrupt_live_pickup(old)
    previous = old.c.model.experiment_model
    saved = load_execution_resume(previous.execution_resume_file_path)
    loaded = _attach_test_rack(experiment_model_factory())
    em = loaded.experiment_model
    assert em.load_experiment(previous.experiment_file_path, previous.experiment_dir_path).valid
    loaded.load_authoritative_execution_runtime()
    assert em.get_execution_plan_snapshot().plan_id == previous.get_execution_plan_snapshot().plan_id
    head = loaded.rack_model.slots[0].printer_head
    assert head is not old.head and head.printer_head_id == old.head.printer_head_id
    assert head.get_stock_id() == old.head.get_stock_id()
    assert old.head.current_volume == 7. and head.current_volume is None

    machines = machine.__wrapped__(qapp, test_profile, tmp_path)
    board = next(machines)
    try:
        c = launch.__wrapped__(experiment_model_factory, board)
        c.machine_data_paths.metadata_root = marker.parent
        t = Trial(c, FakeSerialMain())
        loaded.well_plate.calibrations = c.model.well_plate.calibrations
        loaded.well_plate.apply_calibration_data()
        c.model.well_plate = loaded.well_plate
        c.model.require_array_projection = loaded.require_array_projection
        c.model.experiment_model = em
        c.model.printer_head_manager = loaded.printer_head_manager
        c.model.rack_model = t.r = t.ui.rack_model = loaded.rack_model
        t.r.slots[0].assign_coordinates(SLOT["X"], SLOT["Y"], SLOT["Z"])
        t.head = head
        assert c.rack_recovery_required()
        inspected_home(t)
        return_only(t, marker)
        assert head.current_volume is None and load_execution_resume(em.execution_resume_file_path) == saved
    finally:
        board._gripper_idle_timer.stop()
        next(machines, None)


@pytest.mark.parametrize("case", ["same_id", "other_stock", "duplicate", "displaced", "missing"])
def test_cold_inventory_requires_physical_return_and_reconfirmation(rig, case, monkeypatch):
    t = rig
    marker = interrupted(t)
    if case == "other_stock":
        t.head.change_stock_solution(StockSolution("other", "Other", 1., "x"))
    if case in ("missing", "displaced"):
        t.r.update_slot_with_printer_head(0, None)
    if case in ("duplicate", "displaced"):
        t.r.update_slot_with_printer_head(1, t.head)
        t.r.confirm_slot(1)
    inspected_home(t)
    assert t.c.get_rack_status() == {
        "state": "reviewed_return", "slot": 1,
        "conflicting_slots": (2,) if case in ("duplicate", "displaced") else (),
    }
    if case in ("duplicate", "displaced"):
        from View import QMessageBox
        prompt = Mock(return_value=QMessageBox.Cancel)
        monkeypatch.setattr(QMessageBox, "warning", prompt)
        before = len(t.s.writes)
        RackBox.return_reviewed_head(t.ui)
        assert "same ID appears elsewhere in the rack (2)" in prompt.call_args.args[2]
        assert not t.r.slots[1].confirmed and len(t.s.writes) == before
    return_only(t, marker)
    before = len(t.s.writes)
    assert not t.c.pick_up_printer_head(1 if case in ("duplicate", "displaced") else 0)
    assert len(t.s.writes) == before


@pytest.mark.parametrize("change", ["volume", "stock", "duplicate", "experiment", "reconnect"])
def test_changed_live_context_cannot_adopt_held_head(rig, change):
    t = rig
    marker = interrupt_live_pickup(t)
    if change == "volume":
        t.head.current_volume = None
    elif change == "stock":
        t.head.change_stock_solution(StockSolution("other", "Other", 1., "x"))
    elif change == "duplicate":
        duplicate = PrinterHead(t.head.stock_solution)
        duplicate.printer_head_id = t.head.printer_head_id
        t.r.update_slot_with_printer_head(1, duplicate)
        t.r.confirm_slot(1)
    elif change == "experiment":
        t.c.model.experiment_model._execution_plan_snapshot = copy(
            t.c.model.experiment_model.get_execution_plan_snapshot())
    elif change == "reconnect":
        t.b._regulator_session += 1
        t.b.update_status(_terminal(session=t.b._regulator_session, seq=46, completed=45,
                                   Last_retired=46, __host_rx_monotonic_ns=time.monotonic_ns(), **t.pos))
        # Keep the fresh synthetic status in this connection for the rest of the test.
        status = t.status
        t.status = lambda seq, raw=None, **kwargs: status(seq, raw, session=t.b._regulator_session, **kwargs)
    inspected_home(t)
    return_only(t, marker)


def test_second_interruption_keeps_return_only_even_with_matching_assignment(rig):
    t = rig
    marker = interrupted(t)
    saved = marker.read_bytes()
    inspected_home(t)
    assert t.c.return_reviewed_head(lambda *args: True)
    handoff = next(cmd for cmd in t.b.command_queue.queue if cmd.command_type == "OPEN_GRIPPER")
    while t.b.command_queue.queue[0] is not handoff:
        t.step()
    stale = handoff.handler
    assert t.c.clear_command_queue(confirmed=True)
    t.confirm_clear(t.b.command_queue.command_number, t.last)
    handoff.status = "Completed"
    stale()
    assert marker.read_bytes() == saved and not t.c.return_reviewed_head(lambda *args: True)
    assert_held(t)
    inspected_home(t)
    return_only(t, marker)


def test_different_physical_head_still_requires_investigation(rig):
    t = rig
    marker = interrupted(t)
    t.head.printer_head_id = "different"
    assert not t.c.review_rack_transfer(lambda *args: "loaded")
    assert not t.c.home_machine()
    assert not t.s.writes and marker.exists()


@pytest.mark.parametrize("disposition", ["empty", "loaded"])
def test_live_return_after_print_preserves_inventory_and_completed_experiment(rig, disposition):
    t = rig
    t.head.set_calibration_data(1, 0, 10, Mock(), Mock(), 1300)
    t.click()
    t.drain()
    t.c.print_array(evap_plate_dock_confirmed=True)
    t.drain()
    assert t.wells == ["A1", "B1"]
    em = t.c.model.experiment_model
    progress = load_execution_resume(em.execution_resume_file_path)
    t.click()
    while t.step() != "OPEN_GRIPPER":
        pass
    assert t.c.pause_commands() and t.c.clear_command_queue(confirmed=True)
    t.confirm_clear(t.b.command_queue.command_number, t.last)
    assert t.c.review_rack_transfer(lambda *args: disposition)
    assert t.c.home_machine()
    t.drain()
    t.status(t.last)
    assert not t.c.rack_recovery_required()
    if disposition == "loaded":
        assert t.r.gripper_printer_head is t.head
        t.click()
        t.drain()
    assert t.r.slots[0].printer_head is t.head and t.head.current_volume == pytest.approx(19.8)
    assert t.wells == ["A1", "B1"] and load_execution_resume(em.execution_resume_file_path) == progress


@pytest.mark.parametrize("handoff", [False, True])
def test_loaded_review_preserves_head_through_home_and_ordinary_unload(rig, handoff):
    t = rig
    marker = interrupt_live_pickup(t, handoff)
    before = len(t.s.writes)
    prior = list(t.positions)
    stock = t.head.stock_solution
    assert t.c.review_rack_transfer(lambda *args: "loaded")
    assert marker.exists() and len(t.s.writes) == before and not t.mm.motors_are_homed()
    assert t.c.home_machine()
    assert [c.command_type for c in t.b.command_queue.queue] == ["HOME_Z", "HOME_XY", "HOME_PR_BOTH"]
    for _ in range(3):
        t.step()
        assert marker.exists()
    t.status(t.last)
    assert not marker.exists() and t.mm.motors_are_homed(), t.c.error_occurred_signal.calls
    assert t.r.gripper_printer_head is t.r.expected_gripper_printer_head is t.head
    assert t.head.current_volume == 20 and t.head.stock_solution is stock
    assert t.r.slots[0].locked and t.r.slots[0].confirmed and t.r.gripper_slot_number == 0
    assert t.positions == prior
    t.status(t.last)
    t.click()
    t.drain()
    assert t.r.slots[0].printer_head is t.head and t.r.gripper_printer_head is None


def test_restart_without_assignment_requires_deliberate_return_only(rig):
    t = rig
    marker = interrupted(t)
    t.r.update_slot_with_printer_head(0, None)
    assert t.c.review_rack_transfer(lambda *args: "loaded")
    assert t.c.home_machine()
    t.drain()
    assert marker.exists() and not t.positions and t.mm.motors_are_homed()
    t.status(t.last)
    count = len(t.s.writes)
    t.c.print_array(evap_plate_dock_confirmed=True)
    assert not t.b.set_absolute_X(5000)
    assert not t.c.return_reviewed_head(lambda *args: False)
    assert len(t.s.writes) == count
    assert t.c.return_reviewed_head(lambda *args: True), t.c.error_occurred_signal.calls
    t.drain()
    assert not marker.exists() and not t.wells
    assert t.r.slots[0].printer_head is t.r.gripper_printer_head is None
    assert [(step, pos) for _, step, pos in t.positions] == [
        ("OPEN_GRIPPER", SLOT), ("CLOSE_GRIPPER", dict(SLOT, X=14000))]


def test_held_disable_never_requests_gripper_off(rig):
    t = rig
    interrupted(t)
    errors = list(t.c.error_occurred_signal.calls)
    t.c.toggle_motors()
    assert [c.command_type for c in t.b.command_queue.queue] == ["DISABLE_MOTORS"]
    assert t.c.error_occurred_signal.calls == errors


@pytest.mark.parametrize("event", ["clear", "disconnect", "session", "fault", "mismatch", "waypoint", "cancelled"])
def test_home_interruption_and_late_completion_cannot_release_or_change_inventory(rig, event):
    t = rig
    marker = interrupted(t)
    assert t.c.review_rack_transfer(lambda *args: "loaded")
    assert t.c.home_machine()
    assert t.b.home_motors() is False
    assert not t.c.home_machine()
    assert not t.b.close_gripper()
    assert not t.b.set_absolute_X(500)
    last = t.b.command_queue.queue[-1]
    late = last.handler
    t.step()
    if event == "clear":
        assert t.c.clear_command_queue(confirmed=True)
        t.confirm_clear(43, 41)
    elif event == "disconnect":
        t.b._clear_transport_after_unclean_serial_loss()
        t.c.update_machine_connection_status(False)
    elif event == "session":
        t.b._invalidate_regulator_session()
    elif event == "fault":
        t.b._handle_transport_fault("synthetic failure")
    elif event == "cancelled":
        t.status(41, Last_retired=43, Last_accepted=43)
    else:
        t.step()
        t.step()
        if event == "waypoint":
            t.pos = dict.fromkeys("XYZ", 500)
        else:
            t.pos["Z"] += 1
        t.status(t.last)
    last.status = "Completed"
    late()
    assert marker.exists() and not t.mm.motors_are_homed()
    assert not t.r.gripper_printer_head and t.r.slots[0].printer_head is t.head
    assert_held(t)
    assert not t.c.home_machine()


@pytest.mark.parametrize("event", ["clear", "new_session", "assignment", "busy", "record", "stale",
                                   "refused_z", "refused_xy", "refused_regulators"])
def test_review_only_permits_a_complete_unchanged_home(rig, event, monkeypatch):
    t = rig
    marker = interrupted(t)
    assert t.c.review_rack_transfer(lambda *args: "loaded")
    if event == "clear":
        assert t.c.clear_command_queue(confirmed=True)
        t.confirm_clear(40, 40)
    elif event == "new_session":
        t.b._regulator_session += 1
    elif event == "assignment":
        t.head.printer_head_id = "other"
    elif event == "busy":
        t.mm.machine_free = False
    elif event == "record":
        marker.write_bytes(b"broken")
    elif event == "stale":
        t.b._idle_dispense_at_ns = 0
    else:
        rejected = {"refused_z": "HOME_Z", "refused_xy": "HOME_XY",
                    "refused_regulators": "HOME_PR_BOTH"}[event]
        add = t.b.add_command_to_queue
        monkeypatch.setattr(t.b, "add_command_to_queue",
                            lambda kind, *a, **kw: False if kind == rejected else add(kind, *a, **kw))
    before = len(t.s.writes)
    assert not t.c.home_machine()
    t.b.pump_send_queue()
    assert not t.b.command_queue.queue and len(t.s.writes) == before
    assert marker.exists() and t.c.rack_recovery_required()


def test_review_combined_with_xy_fault_requires_clear_and_full_home(rig):
    t = rig
    marker = interrupt_live_pickup(t)
    t.b._set_xy_motion_recovery_state("clear_required")
    assert not t.c.review_rack_transfer(lambda *args: "loaded")
    assert t.c.clear_xy_motion_recovery()
    t.confirm_clear(46, 45)
    assert t.b.get_xy_motion_recovery_state() == "home_required"
    assert t.c.review_rack_transfer(lambda *args: "loaded"), t.c.error_occurred_signal.calls
    assert t.c.home_machine()
    assert t.b.get_xy_motion_recovery_state() == "home_in_progress"
    t.drain()
    assert t.b.get_xy_motion_recovery_state() == "idle"
    assert not marker.exists() and t.mm.motors_are_homed()


def test_loaded_home_array_and_return_preserves_progress_and_volume(rig):
    t = rig
    t.head.set_calibration_data(1, 0, 10, Mock(), Mock(), 1300)
    interrupt_live_pickup(t)
    prior = list(t.positions)
    assert t.c.review_rack_transfer(lambda *args: "loaded")
    assert t.c.home_machine()
    t.drain()
    t.status(t.last)
    assert not t.wells and t.positions == prior
    t.c.print_array(evap_plate_dock_confirmed=True)
    t.drain()
    assert t.wells == ["A1", "B1"] and t.pos == PARK
    t.click()
    t.drain()
    assert t.r.slots[0].printer_head is t.head and t.head.current_volume == pytest.approx(19.8)


def test_retained_regulator_fault_and_loaded_rack_hold_recover_independently(rig):
    from test_regulator_motion_recovery import _status

    t = rig
    marker = interrupted(t)

    def report(state, receipt=0, request=0):
        t.b.update_status(_status(state=state, receipt=receipt, request=request, current_session=False,
                                  phase=10, reason=9, channel=0, opcode=0xFA, interrupted=1, completed=0,
                                  Last_completed=40, Last_accepted=40, Last_retired=40, Current_command=40,
                                  __host_rx_monotonic_ns=time.monotonic_ns(), **HOME))

    report(1)
    assert not t.c.review_rack_transfer(lambda *args: "loaded")
    assert not t.c.home_machine()
    assert t.c.confirm_regulator_recovery(t.c.regulator_recovery_snapshot())
    receipt = t.b._pending_clear_request["seq32"]
    t.b._on_clear_ack()
    report(2, receipt)
    assert marker.exists() and not t.c.home_machine()
    assert t.c.confirm_regulator_recovery(t.c.regulator_recovery_snapshot())
    request = t.b._regulator_request
    report(3, receipt, request)
    report(0, receipt, request)
    assert t.b.regulator_recovery_state == "idle" and marker.exists()
    assert not t.c.home_machine()
    inspected_home(t)
    return_only(t, marker)


def test_interrupted_unassigned_return_never_allows_dispensing(rig):
    t = rig
    marker = interrupted(t)
    t.r.update_slot_with_printer_head(0, None)
    assert t.c.review_rack_transfer(lambda *args: "loaded")
    assert t.c.home_machine()
    t.drain()
    t.status(t.last)
    assert t.c.return_reviewed_head(lambda *args: True)
    while t.step() != "OPEN_GRIPPER":
        pass
    assert t.c.clear_command_queue(confirmed=True)
    t.confirm_clear(t.b.command_queue.command_number, t.last)
    assert marker.exists() and t.c.rack_recovery_required()
    assert not t.c.return_reviewed_head(lambda *args: True)
    assert_held(t)


def test_rack_review_invalidated_during_prompt(rig):
    t = rig
    from RackTransfer import RackHold

    record = RackHold(t.c.machine_data_paths)
    record.reserve(0, t.head, session=122)

    def change_session(slot, head):
        t.b._invalidate_regulator_session()
        return True

    assert not t.c.review_rack_transfer(change_session)
    assert t.c.rack_recovery_required()
    assert record.path.read_bytes() == record.token


def interrupt_pickup(driver, index):
    """Fail Close at the seat. The next move may be queued but must never execute."""
    from simulation import SimulationFaultPlan

    machine = driver.context.machine
    controller = driver.context.controller
    pickup = [kind for kind, *_ in PICKUP]
    close = pickup.index("CLOSE_GRIPPER")
    before = machine.command_queue.command_number
    faults = []
    machine.simulation_faulted.connect(faults.append)
    assert machine.configure_faults(SimulationFaultPlan(fail_command_numbers={before + close + 1}))
    driver.request_load(index)
    driver.wait_until(lambda: faults and machine.check_if_all_completed()
                      and controller.get_queue_clear_state()["state"] == "idle", "interrupted Load and Clear")
    assert machine.reset_faults()
    assert [f["command_type"] for f in faults] == ["CLOSE_GRIPPER"]

    assert command_types_since(machine, before, "queued") == pickup
    assert command_types_since(machine, before, "executing") == pickup[:close + 1]
    assert command_types_since(machine, before, "completed") == pickup[:close]
    assert command_types_since(machine, before, "canceled") == pickup[close:]
    assert driver.context.model.machine_model.get_current_position_dict_capital() == SLOT
    assert controller.rack_recovery_required() and driver.view.rack_box.review_rack_button.isVisible()


def review_rack(driver, index, head, label):
    import View
    from tests.fakes.fake_qt import drive_modal

    def choose(dialog):
        assert head.printer_head_id in dialog.text() and f"slot {index + 1}" in dialog.text()
        cancel = dialog.button(View.QMessageBox.Cancel)
        assert dialog.defaultButton() == cancel
        options = {None: cancel}
        for action in ("In slot", "Securely held"):
            button, = [b for b in dialog.buttons() if b.text().startswith(action)]
            options[action] = button
        options[label].click()

    drive_modal(driver.app, lambda: driver.click(driver.view.rack_box.review_rack_button), View.QMessageBox, choose)


@pytest.mark.parametrize("choice, interrupt", [
    pytest.param("In slot", False, id="In slot"),
    pytest.param("Securely held", False, id="Securely held"),
    pytest.param("In slot", True, id="interrupted-in-slot"),
    pytest.param("Securely held", True, id="interrupted-held"),
])
def test_no_hardware_application_roundtrip(rack_app, experiment_model_factory, choice, interrupt):
    import View
    from test_execution_recalibration import _started
    from test_execution_two_stock_workflow import _reload
    from tools.qualification.hil.array_observer import snapshot
    from tools.virtual_workflows.page_drivers import RackDriver

    context, controls, errors = rack_app
    c, m, model = context.controller, context.machine, context.model
    # Use a real saved credit so an unintended progress reset would be visible.
    started, stock, well_id = _started(experiment_model_factory)
    _, experiment = _reload(lambda: model, started)
    saved = snapshot(experiment)

    def credited_droplets():
        well = model.well_plate.get_well(well_id)
        return well.get_target_droplets(stock.stock_id) - well.get_remaining_droplets(stock.stock_id)

    credited = credited_droplets()
    assert credited > 0

    rack = model.rack_model
    driver = RackDriver(context)
    index = driver.find_slot_for_stock(stock.stock_id)
    slot = rack.slots[index]
    head = slot.printer_head
    slot.assign_coordinates(SLOT["X"], SLOT["Y"], SLOT["Z"])
    model.location_model.get_obstacles = lambda: []
    box = context.view.rack_box
    queue = m.command_queue
    displayed = []
    c.rack_transfer_changed.connect(lambda: displayed.append(box.gripper_label.text()))
    if interrupt:
        interrupt_pickup(driver, index)
        assert rack.gripper_printer_head is None and slot.printer_head is head
        assert "Inspection required" in box.gripper_label.text()
    else:
        before = queue.command_number
        driver.confirm_and_load(index)
        assert rack.gripper_printer_head is head, errors
        assert f"From slot {index + 1}" in box.gripper_label.text()
        assert command_types_since(m, before, "completed") == [kind for kind, *_ in PICKUP]
        driver.unload(index)
        assert slot.printer_head is head and not c.rack_recovery_required(), errors
        assert box.gripper_label.text() == "Gripper Empty"
        assert f"Loading from slot {index + 1}" in displayed
        assert f"Unloading to slot {index + 1}" in displayed
        # A restored hold has no evidence of the original contents.
        c._rack_storage().reserve(index, head, None)
        box.update_gripper()
    assert m.ser is None and snapshot(experiment) == saved

    before = queue.command_number
    review_rack(driver, index, head, None)
    assert c.rack_recovery_required() and not c.home_machine()
    assert queue.command_number == before
    review_rack(driver, index, head, choice)
    assert box.gripper_label.text() == "Home required" and m.check_if_all_completed()
    assert queue.command_number == before and box.return_reviewed_button.isHidden()
    controls.home_motors()
    home = ["HOME_Z", "HOME_XY", "HOME_PR_BOTH"]
    assert command_types_since(m, before, "sent") == home, errors
    assert command_types_since(m, before, "completed") == home, errors
    assert "Home in progress" in displayed
    assert model.machine_model.get_current_position_dict_capital() == c.expected_position == HOME
    assert snapshot(experiment) == saved

    before = queue.command_number
    if choice == "Securely held" and interrupt:
        assert not c.rack_recovery_required() and rack.gripper_printer_head is head, errors
        assert box.return_reviewed_button.isHidden()
        driver.unload(index)
    elif choice == "Securely held":
        assert c.rack_recovery_required() and rack.gripper_printer_head is None, errors
        assert "Contents unverified" in box.gripper_label.text()
        assert f"Return to slot {index + 1}" in box.gripper_label.text()
        assert not box.return_reviewed_button.isHidden()
        title = "Return head with unverified contents"
        controls.click_with_message_boxes(box.return_reviewed_button, [(title, View.QMessageBox.Cancel)])
        assert c.rack_recovery_required() and queue.command_number == before
        controls.click_with_message_boxes(box.return_reviewed_button, [(title, View.QMessageBox.Yes)])
        driver.wait_until(m.check_if_all_completed, "return after inspection")

    if choice == "Securely held":
        returned = command_types_since(m, before, "completed")
        assert [kind for kind in returned if kind.endswith("_GRIPPER")] == ["OPEN_GRIPPER", "CLOSE_GRIPPER"]
    assert fw.DISPENSE_COMMAND_TYPES.isdisjoint(command_types_since(m, 0, "sent"))
    assert not c.rack_recovery_required() and rack.gripper_printer_head is None, errors
    assert slot.printer_head is head
    assert slot.confirmed == (interrupt and choice == "Securely held")
    assert box.review_rack_button.isHidden() and box.return_reviewed_button.isHidden()
    assert credited_droplets() == credited
    assert snapshot(experiment) == saved
