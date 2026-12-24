"""Offscreen recovery dialog with real application commands and a local queue only."""
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from PySide6 import QtCore, QtWidgets
from shiboken6 import isValid

from tests.calibration_test_utils import ensure_calibration_import_stubs

ensure_calibration_import_stubs()

from CalibrationClasses.View import PrinterHeadRecoveryDialog
from Controller import Controller
from Machine_FreeRTOS import Machine
from Model import MachineModel


@pytest.fixture
def rig(qapp, test_profile, tmp_path):
    state = MachineModel()
    state.machine_connected = True
    state.target_refuel_pressure = 0.6
    state.refuel_pulse_width = 3200
    model = SimpleNamespace(machine_model=state)
    machine = Machine(model, profile=test_profile, black_box_log_dir=tmp_path)
    machine._transport_ready = True
    machine._awaiting_first_status_after_hello = False
    machine.pump_send_queue = Mock()  # No serial device. Drive the real queue below.
    controller = Controller.__new__(Controller)
    QtCore.QObject.__init__(controller)
    controller.machine = machine
    controller.model = model
    state.command_numbers_updated.connect(controller.update_command_numbers)
    queue = machine.command_queue

    def open_dialog():
        session.d = PrinterHeadRecoveryDialog(None, model, controller)
        session.d.open()

    def complete():
        assert len(queue.queue) == 1
        cmd = queue.queue[0]
        seq = cmd.command_number
        cmd.mark_as_sent()
        state.update_command_numbers(seq, seq, seq, seq)
        qapp.processEvents()
        return cmd

    session = SimpleNamespace(open=open_dialog, ctl=controller, m=machine, state=state, queue=queue,
                              complete=complete, tick=qapp.processEvents,
                              pending=lambda: [(c.command_type, c.param1) for c in queue.queue])
    yield session
    if getattr(session, "d", None) is not None and isValid(session.d):
        session.d.hide()
        session.d.deleteLater()
    machine._regulator_timer.stop()
    machine.stop_execution_timer()
    machine._stop_mcu_response_watchdog()


def enter(rig):
    rig.open()
    rig.tick()
    assert rig.pending() == [("REFUEL_VACUUM_ENTER", 764)]
    assert not rig.d.pulse_button.isEnabled()
    entry = rig.complete()
    assert rig.d.pulse_button.isEnabled()
    return entry


@pytest.mark.parametrize("close", ["accept", "reject", "close"])
def test_refused_entry_never_restores_after_clear_resolves(rig, close):
    rig.m._clear_unconfirmed = True
    rig.open()
    rig.tick()
    assert not rig.pending()
    rig.m._clear_unconfirmed = False
    getattr(rig.d, close)()
    rig.tick()
    assert not rig.pending()
    assert rig.d.result() == QtWidgets.QDialog.Rejected
    assert not rig.d.isVisible()


def test_close_before_deferred_entry_is_inert(rig):
    rig.open()
    rig.d.close()
    rig.tick()
    assert not rig.pending()


@pytest.mark.parametrize("method", ["enter_refuel_vacuum_mode", "exit_refuel_vacuum_mode",
                                     "set_refuel_pulse_width"])
@pytest.mark.parametrize("result", [False, None])
def test_refused_step_cannot_confirm_itself_or_issue_followup(rig, method, result):
    if method != "enter_refuel_vacuum_mode":
        enter(rig)

    def refuse(*args, handler=None, **kwargs):
        if handler:
            handler()  # Re-entrant delivery cannot turn refusal into acceptance.
        return result

    rejected = Mock(side_effect=refuse)
    setattr(rig.ctl, method, rejected)
    if method == "enter_refuel_vacuum_mode":
        rig.open()
        rig.tick()
    elif method == "exit_refuel_vacuum_mode":
        rig.d._switch_to_refill_mode()
    else:
        rig.d.accept()
    assert rejected.call_count == 1
    rejected.call_args.kwargs["handler"]()  # Also deliver late.
    rig.tick()
    assert not rig.pending()
    assert not rig.d.pulse_button.isEnabled()
    assert not rig.d.camera_button.isEnabled()
    assert rig.d.isVisible()
    assert "refused" in rig.d.status_label.text().lower()
    assert "queued" not in rig.d.status_label.text().lower()
    rig.d.close()
    assert not rig.pending()
    assert rig.d.result() == QtWidgets.QDialog.Rejected


@pytest.mark.parametrize("transition", ["refill", "restore"])
def test_partial_acceptance_leaves_dialog_blocked_and_cannot_retry_on_close(rig, transition):
    enter(rig)
    if transition == "refill":
        rig.ctl.set_refuel_pulse_width = Mock(return_value=False)
        rig.d._switch_to_refill_mode()
        second = rig.ctl.set_refuel_pulse_width
    else:
        rig.ctl.exit_refuel_vacuum_mode = Mock(return_value=False)
        rig.d.accept()
        second = rig.ctl.exit_refuel_vacuum_mode
    second.assert_not_called()
    first = rig.complete()
    second.assert_called_once()
    first.handler()
    second.call_args.kwargs["handler"]()
    rig.tick()
    assert rig.d.isVisible() and not rig.d.pulse_button.isEnabled()
    assert not rig.d.camera_button.isEnabled()
    assert "queued" not in rig.d.status_label.text().lower()
    rig.d.accept()
    assert rig.d.result() == QtWidgets.QDialog.Rejected
    second.assert_called_once()
    assert not rig.pending()


@pytest.mark.parametrize("event", ["queue_clear_requested", "disconnect_requested",
                                   "machine_disconnected", "board_reset_detected",
                                   "transport_fault", "regulator_motion_failure", "machine_paused"])
def test_interruption_during_restore_cannot_be_undone_by_late_width_completion(rig, event):
    enter(rig)
    rig.d.accept()
    rig.ctl._emit_machine_workflow_interrupted(event)
    rig.complete()
    assert "interrupted" in rig.d.status_label.text().lower()
    assert "unconfirmed" in rig.d.status_label.text().lower()
    rig.d._switch_to_refill_mode()
    rig.d._pulse_refuel()
    rig.d.close()
    assert not rig.pending()
    assert rig.d.result() == QtWidgets.QDialog.Rejected


@pytest.mark.parametrize("block", ["regulator_motion_fault", "_pending_clear_request",
                                    "_clear_unconfirmed", "_disconnect_in_progress",
                                    "_awaiting_first_status_after_hello", "_tx_paused"])
def test_completion_before_fault_notification_cannot_dispatch_saved_target(rig, block):
    enter(rig)
    rig.d.accept()
    setattr(rig.m, block, True)
    rig.queue.queue[0].mark_as_sent()
    rig.state.last_completed_command_num = 2
    rig.queue.complete_confirmed_prefix_before_fault(2)
    rig.queue.cancel_nonterminal_commands()
    rig.tick()
    setattr(rig.m, block, False)
    rig.d.close()
    assert not rig.pending()
    assert rig.d.result() == QtWidgets.QDialog.Rejected


@pytest.mark.parametrize("action", ["pause", "disconnected", "transport_pause", "escape"])
def test_active_interruption_latched_after_reconnect_or_resume(rig, action):
    enter(rig)
    if action == "pause":
        rig.state.pause_commands()
        rig.state.resume_commands()
    elif action == "disconnected":
        rig.state.machine_connected = False
        rig.state.machine_state_updated.emit(False)
        rig.state.machine_connected = True
        rig.state.machine_state_updated.emit(True)
    elif action == "transport_pause":
        rig.state.transport_paused = True
        rig.state.command_numbers_updated.emit()
        rig.state.transport_paused = False
    else:
        rig.ctl.pause_commands = Mock(return_value=True)
        rig.d._pause_from_escape()
        rig.ctl.pause_commands.assert_called_once()
    rig.d._switch_to_refill_mode()
    rig.d.close()
    assert not rig.pending()


@pytest.mark.parametrize("action", ["cancel", "clear", "close", "finish"])
def test_unfinished_entry_and_late_callbacks_do_not_activate_or_restore(rig, action):
    rig.open()
    rig.tick()
    cmd = rig.queue.queue[0]
    cmd.mark_as_sent()
    if action == "cancel":
        rig.queue.update_command_status(1, 0, 1, 1)
    elif action == "clear":
        rig.queue.clear_queue()
    elif action == "finish":
        rig.d.done(QtWidgets.QDialog.Rejected)
    else:
        rig.d.close()
    cmd.handler()
    rig.tick()
    assert not rig.d.pulse_button.isEnabled()
    rig.d.reject()
    assert all(name == "REFUEL_VACUUM_ENTER" for name, _ in rig.pending())


@pytest.mark.parametrize("close", ["accept", "reject", "close"])
def test_explicit_restore_waits_for_both_completions_once(rig, close):
    enter(rig)
    getattr(rig.d, close)()
    assert rig.d.isVisible()
    assert rig.pending() == [("SET_WIDTH_R", 3200)]
    assert "queued" in rig.d.status_label.text().lower()
    rig.queue.mark_command_accepted(2)
    assert "accepted" in rig.d.status_label.text().lower()
    assert rig.pending() == [("SET_WIDTH_R", 3200)]
    width = rig.complete()
    assert rig.d.isVisible()
    assert rig.pending() == [("REFUEL_VACUUM_EXIT", 2162)]
    width.handler()
    rig.tick()
    assert rig.d.isVisible()
    rig.complete()
    assert not rig.d.isVisible()
    assert (rig.d.result() == QtWidgets.QDialog.Accepted) == (close == "accept")
    assert not rig.pending()


def test_refill_then_pull_back_rejects_stale_and_duplicate_callbacks(rig):
    old = enter(rig)
    rig.d._switch_to_refill_mode()
    assert rig.pending() == [("REFUEL_VACUUM_EXIT", 3386)]
    old.handler()
    rig.tick()
    assert not rig.d.pulse_button.isEnabled()
    exit_mode = rig.complete()
    assert rig.pending() == [("SET_WIDTH_R", 5000)]
    exit_mode.handler()
    rig.tick()
    assert not rig.d.camera_button.isEnabled()
    width = rig.complete()
    assert rig.d.camera_button.isEnabled()
    rig.d._switch_to_pull_back_mode()
    width.handler()
    rig.tick()
    assert not rig.d.pulse_button.isEnabled()
    assert rig.pending() == [("REFUEL_VACUUM_ENTER", 764)]
    rig.complete()
    assert rig.d.pulse_button.isEnabled() and not rig.d.camera_button.isEnabled()


@pytest.mark.parametrize("method", ["set_refuel_vacuum_pressure", "set_refuel_pulse_width", "refuel_only"])
def test_failed_edit_or_pulse_never_claims_queued(rig, method):
    enter(rig)
    if method == "set_refuel_vacuum_pressure":
        rig.d.pressure_spin.setValue(-0.5)
    if method == "set_refuel_pulse_width":
        rig.d.pulse_width_spin.setValue(3500)
    setattr(rig.m, method, Mock(return_value=False))
    rig.d._pulse_refuel()
    assert not rig.pending()
    assert "queued" not in rig.d.status_label.text().lower()
    rig.d.close()
    assert not rig.pending()


@pytest.mark.parametrize("action", ["clear", "queue_reset", "disconnect", "pause", "window", "reject"])
def test_interrupt_after_completion_before_qt_delivery_never_restores_target(rig, action):
    enter(rig)
    rig.d.accept()
    width = rig.queue.queue[0]
    width.mark_as_sent()
    rig.state.update_command_numbers(2, 2, 2, 2)
    assert width.status == "Completed" and not rig.pending()
    if action == "clear":
        rig.m._write_frame = Mock()
        rig.m._start_ack_wait = Mock()
        assert rig.ctl.clear_command_queue(confirmed=True)
        rig.m._write_frame.assert_called_once()
        rig.m._on_clear_ack()
    elif action == "queue_reset":
        rig.queue.clear_queue()
    elif action == "disconnect":
        rig.m.disconnect_board = Mock()
        rig.ctl.disconnect_machine()
        rig.m.disconnect_board.assert_called_once()
        rig.state.disconnect_machine()
        rig.state.connect_machine()
    elif action == "pause":
        rig.m.pause_commands = Mock(return_value=True)
        assert rig.ctl.pause_commands()
        rig.state.resume_commands()
    elif action == "window":
        rig.d.close()
    else:
        rig.d.reject()
    width.handler()
    rig.tick()
    assert not rig.pending()
    assert rig.d.result() == QtWidgets.QDialog.Rejected
    assert not rig.d.pulse_button.isEnabled()


@pytest.mark.parametrize("setting,expected", [(None, 2162), (-0.5, 1638), (0.0, 1638)])
def test_missing_width_and_ambient_restore(rig, setting, expected):
    rig.state.refuel_pulse_width = None
    if setting is not None:
        rig.state.target_refuel_pressure = setting
    enter(rig)
    rig.d.restore_close_button.click()
    rig.d.accept()
    assert rig.pending() == [("REFUEL_VACUUM_EXIT", expected)]
    rig.complete()
    assert rig.d.result() == QtWidgets.QDialog.Accepted


def test_disconnected_entry_is_not_queued_for_next_session(rig):
    rig.m._transport_ready = False
    rig.open()
    rig.tick()
    rig.m._transport_ready = True
    rig.d.accept()
    assert not rig.pending()
    assert rig.d.result() == QtWidgets.QDialog.Rejected


def test_rejected_restore_from_queue_guard_does_not_claim_success(rig):
    enter(rig)
    rig.m.regulator_motion_fault = {"fault_id": 123}
    rig.d.restore_close_button.click()
    assert rig.d.isVisible()
    assert "queued" not in rig.d.status_label.text().lower()
    rig.m.regulator_motion_fault = None
    rig.d.reject()
    assert not rig.pending()
    assert rig.d.result() == QtWidgets.QDialog.Rejected


def test_restoring_from_refill_uses_original_settings(rig):
    enter(rig)
    rig.d._switch_to_refill_mode()
    rig.complete()
    rig.complete()
    rig.state.target_refuel_pressure = 2.0
    rig.state.refuel_pulse_width = 5000
    rig.d.restore_close_button.click()
    assert rig.pending() == [("SET_WIDTH_R", 3200)]
    rig.complete()
    assert rig.pending() == [("REFUEL_VACUUM_EXIT", 2162)]
    rig.complete()
    assert rig.d.result() == QtWidgets.QDialog.Accepted


def test_exception_in_second_step_preserves_failure_and_stops(rig):
    enter(rig)
    rig.ctl.exit_refuel_vacuum_mode = Mock(side_effect=RuntimeError("offline failure"))
    rig.d.accept()
    rig.complete()
    assert rig.d.isVisible() and "failed" in rig.d.status_label.text().lower()
    rig.d.close()
    rig.ctl.exit_refuel_vacuum_mode.assert_called_once()
    assert not rig.pending()


def test_accepted_inline_completion_still_waits_for_return_and_qt(rig):
    def inline(**kwargs):
        kwargs["handler"]()
        rig.tick()
        assert not rig.d.pulse_button.isEnabled()
        return True

    rig.ctl.enter_refuel_vacuum_mode = inline
    rig.open()
    rig.tick()
    rig.tick()
    assert rig.d.pulse_button.isEnabled()
    assert not rig.pending()


def test_later_command_frontier_cannot_stand_in_for_refill_exit(rig):
    enter(rig)
    rig.d._switch_to_refill_mode()
    exit_mode = rig.queue.queue[0]
    # A later command from another source advances the cumulative counter.
    later = rig.m.set_refuel_pulse_width(3200)
    exit_mode.mark_as_sent()
    later.mark_as_sent()
    rig.state.update_command_numbers(3, 3, 3, 3)
    assert exit_mode.status == later.status == "Completed"
    rig.tick()
    assert not rig.pending()
    assert not rig.d.pulse_button.isEnabled()
    rig.d.close()
    assert not rig.pending()


def test_confirmed_pull_back_can_still_queue_manual_pulses(rig):
    enter(rig)
    rig.d._pulse_refuel_count(5)
    assert rig.pending() == [("DISPENSE_REFUEL", 5)]
    assert "queued" in rig.d.status_label.text().lower()


@pytest.fixture
def imager(rig, monkeypatch, qapp):
    """Use the reusable imaging window and actual pump, with no serial I/O."""
    from tests.test_droplet_imaging_refuel_panel import _build_droplet_dialog

    messages = []
    parent, _, stub = _build_droplet_dialog(monkeypatch, qapp, status_calls=messages)
    parent.show()
    qapp.processEvents()
    bar = Mock()
    parent.main_window.statusBar = lambda: bar
    parent.controller = rig.ctl
    parent.model.machine_model = rig.state
    rig.m._write_frame = Mock()
    rig.m._start_command_ack_wait = Mock()
    del rig.m.pump_send_queue
    sent = []
    rig.m.command_sent.connect(lambda packet: sent.append(packet["command"]))

    def launch():
        parent.printer_head_recovery_button.click()
        rig.d = parent._printer_head_recovery_dialog

    def reopen_parent():
        parent.controller = stub
        parent.activate_session()
        parent.show()
        qapp.processEvents()
        parent.controller = rig.ctl

    rig.sent, rig.bar, rig.messages = sent, bar, messages
    rig.open, rig.parent, rig.reopen_parent = launch, parent, reopen_parent
    yield rig
    parent.controller = stub
    parent.shutdown()
    parent.deleteLater()


def finish_sent(rig, *, deliver=True):
    command = rig.queue.queue[0]
    assert command.status in {"Sent", "Executing"}
    n = command.command_number
    rig.state.update_command_numbers(n, n, n, n, command_depth=0)
    if deliver:
        rig.tick()
    return command


def recovery_frames(rig):
    return [frame for frame in rig.sent if "REFUEL_VACUUM" in frame or "SET_WIDTH_R" in frame]


class TestM9C9:
    @pytest.mark.parametrize("action", ["close", "reject", "done", "force", "shutdown", "deactivate", "hide"])
    def test_teardown_never_restores(self, imager, action):
        r = imager
        enter(r)
        parent = r.parent
        if action == "force":
            parent._request_imager_force_close()
        elif action == "deactivate":
            parent.deactivate_session()
        elif action == "done":
            parent.done(QtWidgets.QDialog.Accepted)
        else:
            getattr(parent, action)()
        r.tick()
        assert parent._printer_head_recovery_dialog is None
        assert not r.d.isVisible()
        assert r.d.result() == QtWidgets.QDialog.Rejected
        assert "unconfirmed" in r.bar.showMessage.call_args.args[0].lower()
        r.d.accept()
        r.d._switch_to_refill_mode()
        assert recovery_frames(r) == ["<REFUEL_VACUUM_ENTER 1 764,20000,5000>"]
        assert all(name == "STOP_READ_CAMERA" for name, _ in r.pending())
        r.open()
        r.tick()
        assert parent._printer_head_recovery_dialog is None

    @pytest.mark.parametrize("phase", ["opening", "enter", "refill_exit", "refill_width",
                                       "restore_width", "restore_exit", "qt_wait"])
    def test_force_close_invalidates_pending_steps(self, imager, phase):
        r = imager
        r.open()
        if phase != "opening":
            r.tick()
        if phase not in ("opening", "enter"):
            finish_sent(r)
            if phase.startswith("refill"):
                r.d.switch_to_refill_button.click()
            else:
                r.d.restore_close_button.click()
        if phase in ("refill_width", "restore_exit"):
            finish_sent(r)
        command = r.queue.queue[0] if r.pending() else None
        if phase == "qt_wait":
            finish_sent(r, deliver=False)
        before = list(r.sent)
        r.parent._request_imager_force_close()
        if r.pending():
            finish_sent(r)
        if command:
            command.handler()
        r.tick()
        assert r.sent == before
        assert not r.d.isVisible()
        assert not r.d.pulse_button.isEnabled()
        assert r.d.result() == QtWidgets.QDialog.Rejected

    def test_deferred_close_invalidates_before_capture_cleanup_and_denies_reentry(self, imager):
        r = imager
        enter(r)
        r.d.accept()
        width = finish_sent(r, deliver=False)
        r.ctl.get_droplet_capture_ui_state = Mock(return_value={"pending_active": True})
        r.ctl.cancel_pending_droplet_capture = Mock(side_effect=lambda *a, **kw: r.tick())
        r.parent._schedule_imager_close_retry = Mock()
        assert not r.parent.close()
        assert r.parent._session_state == "closing"
        assert not r.d.isVisible()
        r.ctl.get_droplet_capture_ui_state.return_value = {"pending_active": False}
        r.open()
        r.tick()
        assert r.d is None
        r.parent._retry_imager_close_after_stop()
        width.handler()
        r.tick()
        assert r.parent._session_state == "inactive"
        assert recovery_frames(r) == ["<REFUEL_VACUUM_ENTER 1 764,20000,5000>", "<SET_WIDTH_R 2 3200,0,0>"]

    def test_parent_reuse_ignores_old_continuation_and_finished_signal(self, imager):
        r = imager
        enter(r)
        old = r.d
        old.accept()
        width = r.queue.queue[0]
        r.parent.deactivate_session()
        finish_sent(r)
        if r.pending():
            assert r.pending()[0][0] == "STOP_READ_CAMERA"
            finish_sent(r)
        assert not r.pending()
        r.reopen_parent()
        enter(r)
        new = r.d
        assert new is not old
        old.finished.emit(QtWidgets.QDialog.Rejected)
        width.handler()
        old.accept()
        r.tick()
        assert r.parent._printer_head_recovery_dialog is new
        assert new.isVisible() and new.pulse_button.isEnabled()
        assert not r.pending()

    def test_reopen_during_refill_exit_then_deliberate_idle_reopen(self, imager):
        r = imager
        enter(r)
        r.d.switch_to_refill_button.click()
        r.state.update_command_numbers(2, 1, 2, 1, command_depth=1)
        assert r.queue.queue[0].status == "Executing"
        r.d.close()
        r.d.restore_close_button.click()
        assert not r.d.isVisible()
        r.open()
        r.tick()
        assert r.d is None
        assert r.pending() == [("REFUEL_VACUUM_EXIT", 3386)]
        assert r.m._write_frame.call_count == 2
        finish_sent(r)
        assert not r.pending()
        r.state.target_refuel_pressure = 0.75
        r.open()
        r.tick()
        assert r.pending() == [("REFUEL_VACUUM_ENTER", 764)]
        finish_sent(r)
        assert r.d.pulse_button.isEnabled()
        r.d.restore_close_button.click()
        assert r.pending() == [("SET_WIDTH_R", 3200)]
        finish_sent(r)
        assert r.pending() == [("REFUEL_VACUUM_EXIT", 2293)]
        finish_sent(r)
        assert r.d.result() == QtWidgets.QDialog.Accepted
        assert not r.pending()

    @pytest.mark.parametrize("moment", ["open", "deferred", "restart"])
    @pytest.mark.parametrize("busy", ["local", "depth", "executing", "accepted", "busy"])
    def test_idle_required_at_each_entry_boundary(self, imager, moment, busy):
        r = imager
        if moment == "deferred":
            r.open()
        elif moment == "restart":
            enter(r)
            r.d.switch_to_refill_button.click()
            finish_sent(r)
            finish_sent(r)
        last = r.state.last_retired_command_num
        if busy == "local":
            r.queue.add_command("SET_WIDTH_R", 3000, 0, 0)
        elif busy == "depth":
            r.state.update_command_numbers(last, last, last, last, command_depth=1)
        elif busy == "executing":
            r.state.update_command_numbers(last + 1, last, last + 1, last, command_depth=0)
        elif busy == "accepted":
            r.state.update_command_numbers(last, last, last + 1, last, command_depth=0)
        else:
            r.state.machine_free = False
        before = list(r.sent)
        if moment == "open":
            r.open()
            assert r.d is None
        elif moment == "restart":
            r.d.switch_to_pull_back_button.click()
        r.tick()
        assert r.sent == before
        assert all(name != "REFUEL_VACUUM_ENTER" for name, _ in r.pending())
        if moment == "deferred":
            assert not r.d.pulse_button.isEnabled()
            r.d.accept()
            assert r.sent == before

    def test_idle_recheck_precedes_saved_setting_snapshot(self, imager):
        r = imager
        r.open()
        r.state.target_refuel_pressure = 0.75
        r.state.refuel_pulse_width = 3600
        r.tick()
        finish_sent(r)
        r.d.restore_close_button.click()
        assert r.pending() == [("SET_WIDTH_R", 3600)]
        finish_sent(r)
        assert r.pending() == [("REFUEL_VACUUM_EXIT", 2293)]
        finish_sent(r)
        assert r.d.result() == QtWidgets.QDialog.Accepted

    def test_canceling_parent_close_does_not_revive_a_queued_restore(self, imager, monkeypatch):
        r = imager
        enter(r)
        old = r.d
        old.accept()
        width = finish_sent(r, deliver=False)

        def cancel_close(*args):
            # The confirmation dialog can run the pending Qt continuation.
            r.tick()
            r.open()
            assert r.d is None
            return QtWidgets.QMessageBox.No

        monkeypatch.setattr(r.parent, "_should_confirm_close_without_applied_calibration", lambda: True)
        monkeypatch.setattr(r.parent, "_close_without_applied_calibration_message", lambda: "Close?")
        monkeypatch.setattr(QtWidgets.QMessageBox, "question", cancel_close)
        assert not r.parent.close()
        assert r.parent._session_state == "active"
        assert not old.isVisible()
        width.handler()
        r.tick()
        assert not r.pending()
        enter(r)
        assert r.d is not old

    def test_ack_ahead_of_idle_blocks_until_confirmed_retirement(self, imager):
        r = imager
        r.m._session_accepted = 1
        r.open()
        r.tick()
        assert r.d is None and not r.sent
        # Confirmed Clear can retire a canceled command without completing it.
        r.queue.command_number = 1
        r.state.update_command_numbers(1, 0, 1, 1, command_depth=0)
        r.tick()
        assert not r.sent
        enter(r)

    def test_owned_restore_with_real_pump_and_normal_reopening(self, imager):
        r = imager
        r.open()
        r.tick()
        first = r.d
        r.open()
        r.tick()
        assert r.d is first and len(r.sent) == 1
        finish_sent(r)
        first.restore_close_button.click()
        assert r.pending() == [("SET_WIDTH_R", 3200)]
        finish_sent(r)
        assert r.pending() == [("REFUEL_VACUUM_EXIT", 2162)]
        finish_sent(r)
        assert first.result() == QtWidgets.QDialog.Accepted
        assert r.parent._printer_head_recovery_dialog is None
        assert not r.bar.showMessage.called
        enter(r)
        assert r.d is not first
        assert len(r.sent) == 4

    def test_busy_switch_back_requires_new_deliberate_click(self, imager):
        r = imager
        enter(r)
        r.d.switch_to_refill_button.click()
        finish_sent(r)
        finish_sent(r)
        r.m.set_refuel_pulse_width(3600)
        r.d.switch_to_pull_back_button.click()
        assert r.pending() == [("SET_WIDTH_R", 3600)]
        finish_sent(r)
        assert not r.pending() and r.d.switch_to_pull_back_button.isEnabled()
        r.d.switch_to_pull_back_button.click()
        assert r.pending() == [("REFUEL_VACUUM_ENTER", 764)]
        finish_sent(r)
        assert r.d.pulse_button.isEnabled()
