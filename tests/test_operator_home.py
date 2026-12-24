"""LC-001 single operator Home. Real queue frames, no physical devices."""
from datetime import datetime, timezone, timedelta
import hashlib
import json
from types import SimpleNamespace
import sys
import time

import pytest
from PySide6.QtCore import QObject, Signal

import Machine_FreeRTOS as mcu
from tools import hil_pilot_contract as local, operator_home as home, operator_print, service_motion
from test_hil_safe_pilot import bench, pilot, contract, control, firmware
from test_inhibited_pair import rig


class Reader(QObject):
    ackReceived = Signal(object)
    lineReceived = Signal(str)

    def isRunning(self):
        return True


@pytest.fixture
def app(qapp, test_profile, tmp_path):
    machine = mcu.Machine(SimpleNamespace(), profile=test_profile)
    machine.reader = Reader()
    machine.log_reader = Reader()
    machine.port = local.LC001_UART
    machine._regulator_session = 97
    machine._transport_ready = True
    frames = []
    machine._write_frame = frames.append
    path = tmp_path / "home.jsonl"
    trial = home.HomeTrial(machine, "trial", path, lambda: False)
    machine._write_frame(mcu.build_frame(mcu.HELLO, 123, p1=mcu.REGULATOR_HELLO_V1, p2=97, p3=0))
    machine.machine_connected_signal.emit(True)
    machine.log_reader.lineReceived.emit("[Home 2] initial_raw=released")
    # Drive the writer explicitly in these frame-level tests.
    machine.pump_send_queue = lambda: None
    machine.enable_motors()
    machine.home_motors()
    commands = list(machine.command_queue.queue)
    assert [c.command_type for c in commands] == list(home.MOVES)
    yield SimpleNamespace(trial=trial, machine=machine, tx=frames, path=path, commands=commands)
    trial.log.close()
    machine.reader = machine.log_reader = None


def feedback(app, seq, *, stale=False, x=500, session=97):
    values = dict(Current_command=seq, Last_accepted=seq, Last_retired=seq, Last_completed=seq,
                  Transport_paused=0, Pause_watermark_reached=0, Pause_after_seq32=0,
                  Regulator_motion=dict(session=session, state=0, fault_id=0),
                  __host_rx_monotonic_ns=time.monotonic_ns() - (3_000_000_000 if stale else 0))
    app.machine.status_updated.emit(dict(values, Pressure_P=1638, Pressure_R=1638, cmd_depth=0,
                                          Tar_print=1638, Tar_refuel=1638, drop_remain=0, drop_total=0))
    app.machine.status_updated.emit(dict(values, X=x, Y=500, Z=500, P=250, R=250,
                                          print_active=0, refuel_active=0))


def move(app, seq):
    app.machine._write_frame(app.commands[seq-1].frame)
    app.machine.reader.ackReceived.emit(dict(ack_cmd=mcu.CMD_QUEUE_ACK, ack_result="accepted", seq32=seq))


def exercise(app):
    feedback(app, 0)
    move(app, 1)
    feedback(app, 1)
    for seq in (2, 3, 4):
        move(app, seq)


def close(app, done=True):
    app.machine._write_frame(mcu.build_frame(mcu.GOODBYE, 124))
    app.machine.reader.ackReceived.emit(dict(ack_cmd=mcu.BYE_ACK, seq32=124))
    if done:
        app.machine.reader.ackReceived.emit(dict(ack_cmd=mcu.BYE_DONE, seq32=124))
    app.trial.finish()


def test_operator_home_normal_sequence(app):
    assert app.trial.instruction() == "Wait for idle feedback"
    feedback(app, 0)
    assert app.trial.instruction() == "Ready for Enable Motors"
    move(app, 1)
    feedback(app, 1)
    assert app.trial.instruction() == "Ready for Home Motors"
    for seq in (2, 3, 4):
        move(app, seq)
    app.commands[-1].handler()
    feedback(app, 4)
    assert "Controller complete" in app.trial.instruction()
    close(app)
    assert [frame[2] for frame in app.tx] == [mcu.HELLO, *(mcu.CMD_MAP[k] for k in home.MOVES), mcu.GOODBYE]
    assert home.outcome(app.path, "trial")["physical_travel"] == "operator review required"
    with pytest.raises(ValueError):
        home.outcome(app.path, "different")


@pytest.mark.parametrize("fault", ["early", "reset", "stale", "wrong-session", "repeat", "jog", "dispense", "pressure",
                                   "pickup", "expiry", "timeout", "wrong-endpoint", "callback", "bye", "clear"])
def test_failure_cannot_retry_or_claim_a_home(app, fault):
    if fault in ("timeout", "wrong-endpoint", "callback", "bye", "repeat"):
        exercise(app)
        if fault == "timeout":
            app.machine.log_reader.lineReceived.emit("[Stepper 1] wait timeout rem=529 pos=-299470 target=-300000")
            app.machine.xy_motion_faulted.emit({"reason": "home_attempt_failed"})
        if fault not in ("timeout", "callback"):
            app.commands[-1].handler()
        feedback(app, 4, x=499 if fault == "wrong-endpoint" else 500)
    elif fault == "reset":
        assert app.machine.reset_mcu_board() is False
    elif fault != "early":
        feedback(app, 0, stale=fault == "stale", session=96 if fault == "wrong-session" else 97)
    if fault in ("jog", "pickup", "dispense", "pressure"):
        assert app.trial.ready()
    if fault == "clear":
        app.machine._write_frame(mcu.build_frame(mcu.CLEAR_QUEUE, 124))
    if fault == "expiry":
        app.trial.expired = lambda: True
    if fault not in ("callback", "bye", "wrong-endpoint"):
        forbidden = {"jog": "RELATIVE_X", "pickup": "OPEN_GRIPPER", "dispense": "DISPENSE",
                     "pressure": "REGULATE_PRESSURE_P"}.get(fault, "ENABLE_MOTORS")
        before = len(app.tx)
        with pytest.raises(ValueError):
            app.machine._write_frame(mcu.Command(1, forbidden, 0, 0, 0).frame)
        with pytest.raises(ValueError):
            app.machine._write_frame(app.commands[0].frame)
        assert len(app.tx) == before
    close(app, done=fault != "bye")
    assert app.tx[-1][2] == mcu.GOODBYE
    with pytest.raises(ValueError):
        home.outcome(app.path, "trial")
    if fault == "timeout":
        assert "wait timeout rem=529" in app.path.read_text()


def test_no_live_admission_or_standalone_release(monkeypatch):
    for policy in (local, contract):
        monkeypatch.setattr(policy, "HOME_PARENT", None)
    assert local.reserved_pair_image(local.EXIT_REVIEW_BUILD[0])
    with pytest.raises(ValueError):
        local.home_images(None, "a"*40, None, None, ["a"*40], b"")
    assert firmware.main(["--action", "attended-home", "--dry-run", "--pi-host", "offline.invalid",
                          "--bench-mode", "--released-tag", "v1.3.1"]) == 1


@pytest.mark.parametrize("rig", ["c01"], indirect=True)
@pytest.mark.parametrize("fault", [None, "fixture", "app", "recovery", "hardware-start"])
def test_home_owner_and_restoration(rig, pilot, bench, monkeypatch, fault):
    """Use the existing offline printer, virtual option reads and real owner."""
    ns = pilot.worker
    rig.fault = fault
    for name, value in dict(C01_PARENT=None, HOME_PARENT="c"*40,
                            HOME_STORE=pilot.payload["development_store_id"]).items():
        monkeypatch.setattr(contract, name, value)
        monkeypatch.setattr(local, name, value)
        monkeypatch.setitem(ns, name, value)
    original = ns["git_bytes"]

    def blob(repo, spec):
        data = original(repo, spec)
        if spec.endswith(":tools/hil_pilot_contract.py"):
            return data.replace(b"C01_PARENT", b"HOME_PARENT")
        return data

    monkeypatch.setitem(ns, "git_bytes", blob)

    def images(commits, tag, head, **scope):
        assert scope["operator_home"] and scope["single_candidate"]
        return contract.home_images(pilot.dev, head, ns["git_text"], blob, commits, pilot.release)

    monkeypatch.setattr(firmware, "local_pilot_images", images)
    monkeypatch.setattr(home, "fixture", lambda root: {})
    monkeypatch.setattr(operator_print, "desktop_environment", lambda: {})
    monkeypatch.setitem(ns, "probe_debug_adapter", lambda interpreter: "/dev/ttyUSB0")
    monkeypatch.setattr(service_motion.hil, "hil_clock", ns["hil_clock"])
    monkeypatch.setattr(service_motion.hil, "hil_boot_id", control.hil_boot_id)
    monkeypatch.setitem(sys.modules, "service_motion", service_motion)
    gates = []

    def gate(db, session, run, stage):
        gates.append(stage)
        service_motion.open_gate(db, session, run, stage, 120)
        nonce, = db.execute("SELECT nonce FROM motion_2019_gates WHERE session=? AND stage=?",
                            (session, stage)).fetchone()
        service_motion.answer_gate(db, session, run, stage, nonce, not stage.endswith("-"+str(fault)))
        return service_motion.gate_receipt(db, session, stage)

    monkeypatch.setattr(service_motion, "wait_for_operator", gate)
    launches = []

    def launch(owner, request, config, state, folder):
        assert state.role == "development" and state.payload["flash_transaction_id"] == owner.id == rig.key
        assert gates == ["home-fixture"] and folder.name == "operator-home"
        assert pilot.dispatched == [pilot.candidate]
        launches.append(owner.id)
        if fault == "app":
            raise ValueError("Home app failed")
        return {"status": "passed"}

    monkeypatch.setattr(operator_print, "launch", launch)
    expiry = (datetime.now(timezone.utc) + timedelta(minutes=40)).isoformat()
    code, report, receipt = pilot.attempt("--action", "attended-home", "--bench-mode", "--execute",
        "--candidate-commit", pilot.commit, "--pilot-machine-uuid", pilot.uuid, "--pilot-expires-utc", expiry,
        "--operator", "offline operator", "--attended-home-id", rig.key, "--attended-confirmation", contract.ATTENDED_HOME)
    assert "remote_roundtrip" in receipt, receipt.get("failure")
    remote = receipt["remote_roundtrip"]
    assert (code == 0) == (fault is None), [s.get("error") for s in remote.get("stages", [])]
    assert contract.requires_windows_heartbeat(pilot.last_request)
    assert len(rig.option_commands) == 3
    if fault == "hardware-start":
        assert not gates and not launches and pilot.candidate not in pilot.dispatched
        assert remote["final_evidence_verified"] and remote["final_firmware_role"] == "released"
        return
    assert gates == ["home-fixture", "print-recovery"]
    assert launches == ([] if fault == "fixture" else [rig.key])
    if fault == "recovery":
        assert pilot.dispatched == [pilot.candidate] and "leave" not in bench[0]
        assert control.hil_lookup(rig.root, rig.key)["state"] == "recovery-required"
        # Only an independently confirmed release may resolve this hold.
        monkeypatch.setattr(firmware, "_git_text", lambda *unused: pilot.commit)

        def recovery_blob(repo, ref):
            name = ref.split(":", 1)[1]
            if name == pilot.artifact:
                return pilot.candidate
            return (firmware.REPO_ROOT / name).read_text(encoding="utf-8").encode()

        monkeypatch.setattr(firmware, "_git_bytes", recovery_blob)
        args = ["--action", "restore-released", "--bench-mode", "--recovery-of", str(report),
                "--pilot-expires-utc", expiry, "--execute"]
        assert firmware.main(["--pi-host", "offline.invalid", "--released-tag", "v1.3.1", *args,
                              "--attended-confirmation", contract.PRINT_RECOVERY]) == 1
        assert pilot.dispatched == [pilot.candidate]
        code, _, restored = pilot.attempt(*args, "--attended-confirmation", contract.HOME_RECOVERY)
        assert code == 0, restored.get("remote_roundtrip", {}).get("failure", restored.get("failure"))
        assert pilot.dispatched == [pilot.candidate, pilot.release]
        assert restored["remote_roundtrip"]["final_evidence_verified"]
        assert launches == [rig.key]
    else:
        assert pilot.dispatched == [pilot.candidate, pilot.release]
        assert remote["final_evidence_verified"] and remote["final_firmware_role"] == "released"
        assert remote["stages"][-1]["safe_validation"]["result_count"] == 30
    if fault is None:
        for change in ({"operator": ""}, {"attended_confirmation": contract.ATTENDED_PRINT},
                       {"development_artifact_sha256": contract.PRINT_IMAGE}, {"machine_uuid": "other"}):
            with pytest.raises(ValueError):
                contract.check_home_request(dict(pilot.last_request, **change))
        rig.fault = "extra-change"
        with pytest.raises(ValueError, match="exclusive"):
            images([pilot.commit], pilot.tag, pilot.commit, operator_home=True, single_candidate=True)


def test_real_queue_reader_and_shutdown(qapp, test_profile, tmp_path, monkeypatch):
    from test_recovery_reader_boundaries import _ack, _connect_fake_reader, _frame, _status, _tlv
    from test_regulator_motion_recovery import _outcome

    board = mcu.Machine(SimpleNamespace(), profile=test_profile)
    deliver = _connect_fake_reader(board)
    board.port = local.LC001_UART
    board.log_reader = Reader()
    # No serial threads, pins or physical devices in this test.
    monkeypatch.setattr(board, "begin_log_thread", lambda: True)
    monkeypatch.setattr(board, "disconnect_handler", lambda: None)
    # Forward the four retirement counters as Controller.update_command_numbers does.
    board.status_updated.connect(lambda d: board.update_command_numbers(
        d["Current_command"], d["Last_completed"], d["Last_accepted"], d["Last_retired"]))
    trace = tmp_path / "home.jsonl"
    trial = home.HomeTrial(board, "trial", trace, lambda: False)
    port = board.ser

    def status(seq):
        for chunk in (0, 1):
            raw = _status(_outcome(seq=seq, session=trial.link), chunk, completed=seq, receipt_field=b"",
                          position=(500, 500, 500))
            fields = mcu.parse_tlvs(raw[3:-2])
            for key in ((0x23, 0x24) if chunk else (0x12, 0x13, 0x14, 0x15)):
                fields[key] = (250 if chunk else 1638).to_bytes(len(fields[key]), "little")
            deliver(_frame(raw[2:3] + b"".join(_tlv(k, v) for k, v in fields.items())))
        assert not trial.error, trace.read_text()[-600:]

    try:
        board._send_hello()
        deliver(_ack(mcu.HELLO_ACK, trial.hello, _tlv(mcu.ACK_TLV_CAPABILITIES, (63).to_bytes(4, "little"))))
        status(0)
        assert trial.ready(), trace.read_text()[-650:]
        board.enable_motors()
        board.pump_send_queue()
        assert trial.sent == 1, trace.read_text()[-650:]
        deliver(_ack(mcu.CMD_QUEUE_ACK, 1, _tlv(mcu.ACK_TLV_RESULT, b"\x01")))
        status(1)
        board.home_motors()
        for seq in (2, 3, 4):
            board.pump_send_queue()
            assert trial.sent >= seq, trace.read_text()[-650:]
            deliver(_ack(mcu.CMD_QUEUE_ACK, seq, _tlv(mcu.ACK_TLV_RESULT, b"\x01")))
        board.log_reader.lineReceived.emit("[Home 1] final position")
        status(4)
        assert trial.ready() and trial.done, trace.read_text()[-650:]
        board.disconnect_board()
        deliver(_ack(mcu.BYE_ACK, trial.bye))
        deliver(_ack(mcu.BYE_DONE, trial.bye))
        trial.finish()
        assert [frame[2] for frame in port.writes] == [
            mcu.HELLO, *(mcu.CMD_MAP[op] for op in home.MOVES), mcu.GOODBYE]
        assert home.outcome(trace, "trial")["accepted"] == 4
    finally:
        board.stop_execution_timer()
        board._stop_mcu_response_watchdog()
        board._cancel_pending_acks()
        trial.log.close()
        board.reader = board.log_reader = board.ser = None


def test_window_limits_only_the_operator_session(app):
    from PySide6.QtWidgets import QMainWindow, QWidget, QTabWidget

    view = QMainWindow()
    view.rack_box, view.pressure_box = QWidget(view), QWidget(view)
    view.movement_box, view.tab_widget = QWidget(view), QTabWidget(view)
    view.tab_widget.addTab(QWidget(), "Well Plate")
    view.tab_widget.addTab(view.movement_box, "Movement")
    controller = SimpleNamespace(_reject_physical_action=lambda action: None)
    app.trial.bind_window(SimpleNamespace(view=view, controller=controller))
    assert view.tab_widget.currentWidget() is view.movement_box
    assert not view.tab_widget.isTabEnabled(0) and not view.rack_box.isEnabled()
    assert controller._reject_physical_action("machine connection") is None
    assert controller._reject_physical_action("balance connection") and app.trial.error
    assert controller._reject_physical_action("machine disconnection") is None
    view.close()


def test_geometry_and_pending_rack_hold(tmp_path, monkeypatch):
    root = tmp_path / "machines" / local.LC001_MACHINE_UUID
    (root / "config").mkdir(parents=True)
    (root / "metadata").mkdir()
    path = root / "config/Locations.json"
    path.write_bytes(b"verified")
    monkeypatch.setattr(home, "GEOMETRY", {path.name: hashlib.sha256(b"verified").hexdigest()})
    assert home.fixture(tmp_path.resolve()) == home.GEOMETRY
    path.write_bytes(b"changed")
    with pytest.raises(ValueError, match="fixture changed"):
        home.fixture(tmp_path.resolve())
    (root / "metadata/rack-transfer.pending").touch()
    with pytest.raises(ValueError, match="rack transfer"):
        home.fixture(tmp_path.resolve())
