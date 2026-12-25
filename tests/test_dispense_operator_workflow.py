"""Qt operator recovery on a disposable two-well plate and memory-only UART."""
from pathlib import Path
import struct
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from PySide6 import QtCore, QtGui, QtWidgets

import Machine_FreeRTOS as mfr
from Controller import Controller
from ExecutionResumeStore import load_execution_resume
from Model import MachineModel
from View import MainWindow, ConnectionWidget, ExperimentDesignDialog
from test_authoritative_execution_load import _attach_test_rack
from test_dispense_receipt_conflict import ArrayTrial, FULL, assert_held, check_reviewed_dispatch
from test_regulator_motion_recovery import _outcome
from test_mcu_reader_liveness import LiveSerial
from test_recovery_reader_boundaries import (
    TRUNCATED_RECEIPTS,
    _ack, _ambiguous, _assert_unresolved, _delivery, _frame, _open, _status, _tlv, machine,
)


class Wire(LiveSerial):
    @property
    def in_waiting(self):
        with self._lock:
            return len(self._buf)


def _idle_frame(session, seq):
    motion = struct.pack("<7B6I", 1, 0, 0, 0, 0, 0, 0, 0, 0, 0, session, 0, 0)
    tags = b"".join(_tlv(tag, struct.pack("<I", value)) for tag, value in
                    ((0x50, 0), (0x51, seq), (0x52, seq), (0x53, seq), (0x54, seq), (0x55, 0)))
    return _frame(bytes([mfr.CMD_STATUS]) + tags + _tlv(0x56, bytes(1))
                  + _tlv(0x57, bytes(1)) + _tlv(0x58, motion))


@pytest.fixture
def app_plate(qtbot, experiment_model_factory, machine, test_profile, monkeypatch, request):
    def factory():
        model = _attach_test_rack(experiment_model_factory())
        QtCore.QObject.__init__(model)
        return model

    trial = ArrayTrial(factory, machine)
    interrupted = getattr(request, "param", "A1")
    if interrupted == "B1":
        trial.status(FULL)
        assert trial.credits == [("A1", trial.sid, 10)]
        pending, = load_execution_resume(trial.em.execution_resume_file_path).intents
        trial.wid, trial.seq = pending.well_id, pending.command_seq32
        assert trial.sends[-1] == mfr.build_frame(mfr.CMD_MAP["DISPENSE"], trial.seq, p1=10, p2=0, p3=123)
        machine._on_queue_ack(trial.seq, {"ack_result": "accepted"})
    assert trial.wid == interrupted
    receipt = _outcome(seq=trial.seq, counts=(6,) * 4, reason=2)
    # Use the real allocation and captured requests. Replace the synthetic
    # array runner's signal consumers with normal controller construction.
    machine.status_updated.disconnect()
    machine.transport_faulted.disconnect()
    # Keep the controller that attached the receipt writer and the GUI
    # controller on the very same runtime object, including on replacement.
    model = trial.ctrl.model = machine.model = trial.runtime
    model.machine_model = MachineModel()
    model.machine_model.connect_machine()
    model.droplet_camera_model = Mock()
    model.get_default_machine_port = lambda: "FAKE_MAIN"
    model.get_default_balance_port = lambda: ""
    model.set_default_machine_port = Mock()
    monkeypatch.setattr(Controller, "connect_droplet_camera_signals", lambda self: None)
    monkeypatch.setattr("Controller.comports", lambda: pytest.fail("hardware enumeration"))
    ctrl = Controller(machine, model, profile=test_profile)
    ctrl._port_info["FAKE_MAIN"] = SimpleNamespace(vid=None, pid=None, description="mock")
    window = MainWindow.__new__(MainWindow)
    QtWidgets.QMainWindow.__init__(window)
    window.model, window.controller, window.profile = model, ctrl, test_profile
    window._init_delivery_recovery_ui()
    widget = ConnectionWidget(window, model, ctrl)
    window.setCentralWidget(widget)
    ports = []

    def serial(port, *args, **kw):
        assert port == "FAKE_MAIN"
        ports.append(Wire())
        return ports[-1]

    monkeypatch.setattr(mfr.secrets, "randbits", lambda n: 456)
    machine._serial_factory = serial
    machine.port = "FAKE_MAIN"
    machine.ser = serial(machine.port)
    machine._write_frame = mfr.Machine._write_frame.__get__(machine)
    machine._start_ack_wait = mfr.Machine._start_ack_wait.__get__(machine)
    machine.begin_reader_thread()
    try:
        # The interrupted runner is idle. Clearing a still-running array
        # deliberately hard-aborts the plan and is not a recovery action.
        assert ctrl.clear_command_queue(confirmed=True)
        seq = machine._pending_clear_request["seq32"]
        ports[0].append_inbound(_ack(mfr.CLEAR_ACK, seq) + _status(receipt, 0))
        qtbot.waitUntil(ctrl.dispense_verification_pending, timeout=2000)
        qtbot.waitUntil(lambda: "Waiting" in window.delivery_recovery_label.text())
        yield trial, ctrl, window, widget.machine_connect_button, ports
    finally:
        machine._cancel_pending_acks()
        if machine.reader:
            machine.reader.stop()
            assert machine.reader.wait(2000)
        window.deleteLater()


def _disconnect(qtbot, app_plate):
    trial, ctrl, _, button, ports = app_plate
    board = trial.board
    button.click()
    goodbye = board._goodbye_seq32
    assert ports[0].writes[-1][2] == mfr.GOODBYE
    ports[0].append_inbound(_ack(mfr.BYE_ACK, goodbye) + _ack(mfr.BYE_DONE, goodbye))
    qtbot.waitUntil(lambda: board.ser is None and button.isEnabled())
    assert not ctrl.model.machine_model.is_connected() and not ports[0].is_open
    assert board.reader is None


def _connect(qtbot, app_plate, caps, *, status=b""):
    trial, ctrl, _, button, ports = app_plate
    button.click()
    assert len(ports) == 2 and ports[1].writes[0][2] == mfr.HELLO
    hello = trial.board._next_ctl_seq32 - 1
    ack = _ack(mfr.HELLO_ACK, hello, _tlv(mfr.ACK_TLV_CAPABILITIES, struct.pack("<I", caps)))
    ports[1].append_inbound(ack + status)
    qtbot.waitUntil(ctrl.model.machine_model.is_connected)
    assert not ctrl.model.machine_model.motors_are_homed()


def _reconnect(qtbot, app_plate):
    """Keep the first synchronized status separate to check that Hello alone cannot release a count."""
    trial, ctrl, *_ = app_plate
    caps = trial.board._transport_capabilities
    _disconnect(qtbot, app_plate)
    assert ctrl.dispense_verification_pending()
    assert not trial.em.get_execution_resume_eligibility().get("review_dispense")
    _connect(qtbot, app_plate, caps)
    assert ctrl.dispense_verification_pending()
    assert not trial.em.get_execution_resume_eligibility().get("review_dispense")


@pytest.mark.parametrize("mode", ["clean", "malformed", "failed_release", "changed_file"])
def test_qt_disconnect_reconnect_and_recovery(qtbot, app_plate, mode, monkeypatch):
    trial, ctrl, window, button, ports = app_plate
    em = trial.em
    path = Path(em.execution_resume_file_path)
    held = path.read_bytes()
    _reconnect(qtbot, app_plate)
    if mode == "failed_release":
        monkeypatch.setattr(em, "_save_active_execution_resume", Mock(side_effect=OSError("volume offline")))
    elif mode == "changed_file":
        path.write_bytes(held + b"\n")  # disposable external edit, same decoded data
    elif mode == "malformed":
        ports[1].append_inbound(_ambiguous("reverse"))
    ports[1].append_inbound(_idle_frame(456, 0))
    qtbot.waitUntil(lambda: not ctrl.dispense_verification_pending())
    assert ctrl.model.experiment_model is em
    if mode != "clean":
        qtbot.waitUntil(lambda: "unresolved" in window.delivery_recovery_label.text())
        assert trial.board._transport_fault_report
        _assert_unresolved(trial)
        assert path.read_bytes() == held + (b"\n" if mode == "changed_file" else b"")
        assert not trial.board.add_command_to_queue("DISPENSE", 10, 0, 0)
        assert button.isEnabled()
    else:
        qtbot.waitUntil(lambda: "review available" in window.delivery_recovery_label.text())
        assert ctrl.dispense_review_blocker()
        # Simulate verified machine readiness. No motion or homing command.
        model = ctrl.model.machine_model
        model.motors_enabled = model.motors_homed = True
        assert not ctrl.dispense_review_blocker()
        before = path.read_bytes()
        assert not ctrl.review_interrupted_dispense(em, lambda _: False)
        assert path.read_bytes() == before
        assert ctrl.review_interrupted_dispense(em, lambda _: True)
        qtbot.waitUntil(lambda: not window.delivery_recovery_label.text())
        _, reopened = _open(trial.factory, em)
        row = _delivery(trial, reopened)
        assert (row["credited"], row["outstanding"]) == (6, 4)
        assert not reopened.get_execution_resume_eligibility().get("review_dispense")
    assert len(trial.sends) == 1 and not trial.credits
    assert [f[2] for p in ports for f in p.writes] == [mfr.CLEAR_QUEUE, mfr.GOODBYE, mfr.HELLO]


def _editor(trial, window):
    editor = ExperimentDesignDialog(trial.em, window)
    editor._auto_timer.stop()
    editor.auto_update_chk.setChecked(False)
    evidence = trial.em.get_execution_resume_eligibility()["dispense_evidence"]
    assert f"{trial.wid} / {trial.sid}" in evidence and "6 print" in evidence
    assert not editor.finish_btn.isEnabled()
    guidance, action = editor._recovery_options(trial.em.execution_recovery_report())
    assert action is None
    for message in (editor.lifecycle_banner.text(), guidance):
        assert message.startswith("Waiting for delivery verification.")
        assert message.count(evidence) == 1
    return editor


def test_cancel_exit_and_experiment_changes_then_review_in_editor(qtbot, app_plate, monkeypatch):
    trial, ctrl, window, button, ports = app_plate
    em = trial.em
    held = Path(em.execution_resume_file_path).read_bytes()
    editor = _editor(trial, window)
    warnings = []

    def cancel(box):
        assert "pending" in box.windowTitle()
        assert box.defaultButton() is box.escapeButton() is box.button(QtWidgets.QMessageBox.Cancel)
        warnings.append(box.text())
        box.defaultButton().click()

    monkeypatch.setattr(QtWidgets.QMessageBox, "exec", cancel)
    monkeypatch.setattr(QtWidgets.QMessageBox, "warning", lambda *a: pytest.fail(str(a)))
    try:
        event = QtGui.QCloseEvent()
        window.closeEvent(event)
        assert not event.isAccepted() and len(warnings) == 1
        assert editor._on_new_experiment() is False and len(warnings) == 2
        draft = trial.factory().experiment_model
        editor._set_editor_model(draft)
        with editor._editor_handoff() as live:
            assert live is None
        assert len(warnings) == 3
        editor._set_editor_model(em)
        assert ctrl.model.experiment_model is em and ctrl.dispense_verification_pending()
        assert Path(em.execution_resume_file_path).read_bytes() == held
        assert [w[2] for w in ports[0].writes] == [mfr.CLEAR_QUEUE]
        _reconnect(qtbot, app_plate)
        assert len(warnings) == 3
        ports[1].append_inbound(_idle_frame(456, 0))
        qtbot.waitUntil(lambda: "review available" in editor.lifecycle_banner.text())
        assert editor.finish_btn.isEnabled()
        assert editor._recovery_options(em.execution_recovery_report())[1] is None
        ctrl.model.machine_model.motors_enabled = ctrl.model.machine_model.motors_homed = True
        assert editor._recovery_options(em.execution_recovery_report())[1] == "Review interrupted dispense"
        before = Path(em.execution_resume_file_path).read_bytes()
        editor._confirm_dispense_review = lambda _: False
        editor.finish_btn.click()
        assert Path(em.execution_resume_file_path).read_bytes() == before
        editor._confirm_dispense_review = lambda _: True
        editor.finish_btn.click()
        assert editor.result() == QtWidgets.QDialog.Accepted
        assert ctrl.get_array_run_state() == "resume_ready"
        assert ctrl.model.well_plate.get_well(trial.wid).get_remaining_droplets(trial.sid) == 4
        _, em = _open(trial.factory, em)
        assert _delivery(trial, em)["credited"] == 6
        assert len(ports[1].writes) == 1 and len(trial.sends) == 1
    finally:
        editor.deleteLater()


@pytest.mark.parametrize("kind", ["invalid_reason", *TRUNCATED_RECEIPTS])
def test_unresolved_after_ambiguous_evidence_allows_disconnect_and_reconnect(qtbot, app_plate, kind):
    _, _, _, _, ports = app_plate
    ports[0].append_inbound(_ambiguous(kind))
    reconnect_unresolved(qtbot, app_plate)


@pytest.mark.parametrize("app_plate", ["B1"], indirect=True)
def test_conflicting_second_well_after_reconnect(qtbot, app_plate):
    trial, _, _, _, ports = app_plate
    # A later report claims seven pairs for the same command that reported six.
    ports[0].append_inbound(_status(_outcome(seq=trial.seq, counts=(7,) * 4, reason=2), 1))
    reopened = reconnect_unresolved(qtbot, app_plate)
    assert_held(trial, reopened, expected=(6, 7))
    assert reopened.progress_data["A1"]["reagents"][trial.sid]["added_droplets"] == 10


def reconnect_unresolved(qtbot, app_plate):
    trial, ctrl, window, _, ports = app_plate
    qtbot.waitUntil(lambda: "unresolved" in window.delivery_recovery_label.text())
    assert not ctrl.dispense_verification_pending()
    _disconnect(qtbot, app_plate)
    caps = mfr.REQUIRED_TRANSPORT_CAPS | mfr.TRANSPORT_CAP_REGULATOR_MOTION | mfr.TRANSPORT_CAP_DISPENSE_RESULT
    _connect(qtbot, app_plate, caps, status=_idle_frame(456, 0))
    qtbot.waitUntil(lambda: trial.board.array_recovery_boundary() == (456, 0))
    assert not trial.board._transport_fault_report
    assert "unresolved" in window.delivery_recovery_label.text()
    for opcode in mfr.DISPENSE_COMMAND_TYPES:
        assert not trial.board.add_command_to_queue(opcode, 1, 0, 0)
        assert not trial.board.send_command_to_board(mfr.Command(1, opcode, 1, 0, 0))
    assert len(ports[1].writes) == 1
    assert len(trial.sends) == (2 if trial.wid == "B1" else 1)
    return _assert_unresolved(trial)


@pytest.mark.parametrize("app_plate", ["B1"], indirect=True)
def test_review_second_well_after_reconnect(qapp, qtbot, app_plate, monkeypatch):
    from tests.fakes.fake_qt import drive_modal
    from test_execution_pass_start_cache import _preflight_and_prepare
    from test_execution_two_stock_workflow import _reload
    from tracked_array_helpers import wire_tracked_array
    from tools.qualification.hil.array_observer import snapshot

    trial, ctrl, window, _, ports = app_plate
    editor = _editor(trial, window)
    monkeypatch.setattr(QtWidgets.QMessageBox, "warning", lambda *a: pytest.fail(str(a)))
    try:
        _reconnect(qtbot, app_plate)
        ports[1].append_inbound(_idle_frame(456, 0))
        qtbot.waitUntil(lambda: "review available" in editor.lifecycle_banner.text())
        # Readiness is modeled here. The full Qt scenario drives Enable and Home.
        assert ctrl.dispense_review_blocker()
        ctrl.model.machine_model.motors_enabled = ctrl.model.machine_model.motors_homed = True
        assert not ctrl.dispense_review_blocker()

        def review(button):
            def choose(box):
                assert box.windowTitle() == "Review interrupted dispense"
                assert "B1" in box.text() and trial.sid in box.text()
                assert "6 pairs" in box.text() and "4 pairs" in box.text()
                assert box.defaultButton() == box.button(QtWidgets.QMessageBox.Cancel)
                box.button(button).click()
            drive_modal(qapp, editor.finish_btn.click, QtWidgets.QMessageBox, choose)

        held = snapshot(trial.em)
        before = trial.board.command_queue.command_number
        review(QtWidgets.QMessageBox.Cancel)
        assert snapshot(trial.em) == held and trial.board.command_queue.command_number == before
        review(QtWidgets.QMessageBox.Yes)
        assert editor.result() == QtWidgets.QDialog.Accepted
        assert ctrl.get_array_run_state() == "resume_ready"
        assert trial.board.command_queue.command_number == before
        assert len(ports[1].writes) == 1 and len(trial.sends) == 2
    finally:
        editor.deleteLater()

    loaded, em = _reload(trial.factory, trial.em)
    row = _delivery(trial, em)
    assert (row["credited"], row["outstanding"]) == (6, 4)
    assert em.progress_data["A1"]["reagents"][trial.sid]["added_droplets"] == 10
    head = next(h for h in loaded.printer_head_manager.get_all_printer_heads()
                if not h.is_calibration_chip() and h.get_stock_id() == trial.sid)
    _preflight_and_prepare(em, head)
    credits = []
    resumed = wire_tracked_array(loaded, trial.board, trial.stock, credits.append)
    assert resumed._start_array_run_context()
    assert resumed._fill_array_lookahead(), resumed.error_occurred_signal.calls
    assert not credits
    document = load_execution_resume(em.execution_resume_file_path)
    dispense_codes = {mfr.CMD_MAP[k] for k in mfr.DISPENSE_COMMAND_TYPES}
    frame, = [f for f in ports[1].writes if f[2] in dispense_codes]
    check_reviewed_dispatch(frame, document, "B1", 4)


def test_pending_exit_can_proceed_through_orderly_shutdown(qtbot, app_plate, monkeypatch):
    trial, ctrl, window, button, ports = app_plate
    window._ensure_close_disconnect_signal_hook()
    window._show_close_disconnect_dialog = Mock()
    window._dismiss_close_disconnect_dialog = Mock()
    window.close = Mock()
    calls = []

    def leave(box):
        calls.append(box.windowTitle())
        next(b for b in box.buttons() if box.buttonRole(b) == QtWidgets.QMessageBox.DestructiveRole).click()

    monkeypatch.setattr(QtWidgets.QMessageBox, "exec", leave)
    event = QtGui.QCloseEvent()
    window.closeEvent(event)
    assert calls == ["Delivery verification pending"] and not event.isAccepted()
    seq = trial.board._goodbye_seq32
    ports[0].append_inbound(_ack(mfr.BYE_ACK, seq) + _ack(mfr.BYE_DONE, seq))
    qtbot.waitUntil(lambda: window.close.called)
    window.closeEvent(event)
    assert event.isAccepted() and len(calls) == 1
    assert not ports[0].is_open
    _assert_unresolved(trial)


def test_same_session_release_needs_original_live_experiment(qtbot, app_plate):
    trial, ctrl, window, _, ports = app_plate
    original = Path(trial.em.execution_resume_file_path).read_bytes()
    # Even an identical reload from the same folder is a new live owner.
    _, ctrl.model.experiment_model = _open(trial.factory, trial.em)
    assert not ctrl.dispense_verification_pending()
    wait = trial.board.wait_ms(10)
    ack = _ack(mfr.CMD_QUEUE_ACK, wait.command_number,
               _tlv(mfr.ACK_TLV_RESULT, bytes([mfr.ACK_RESULT_ACCEPTED])))
    ports[0].append_inbound(ack + _idle_frame(123, wait.command_number))
    qtbot.waitUntil(lambda: bool(trial.board._transport_fault_report))
    qtbot.waitUntil(lambda: "unresolved" in window.delivery_recovery_label.text())
    assert Path(trial.em.execution_resume_file_path).read_bytes() == original
    _assert_unresolved(trial)
    assert len(trial.sends) == 1 and not trial.credits
