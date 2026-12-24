from contextlib import closing
from datetime import datetime, timedelta, timezone
import hashlib
import io
import json
import os
from pathlib import Path
import sqlite3
import sys
from types import SimpleNamespace
from uuid import uuid4

import pytest

from test_hil_safe_pilot import bench, contract, control, firmware, pilot
from tools import operator_print as printing, service_motion
from tools import run_development_app as launcher


@pytest.mark.parametrize("fault", [None, "geometry", "wrong-design", "fixture", "app", "recovery"])
def test_print_session_owns_candidate_app_and_release(pilot, bench, monkeypatch, fault):
    session = str(uuid4())
    for key, value in dict(PRINT_IMAGE=hashlib.sha256(pilot.candidate).hexdigest(),
                           PRINT_APP_TREE="e"*40, INHIBITED_TAG_COMMIT="e"*40,
                           INHIBITED_RELEASE=hashlib.sha256(pilot.release).hexdigest()).items():
        monkeypatch.setattr(contract, key, value)
        monkeypatch.setitem(pilot.worker, key, value)
    def read_source(repo, spec):
        if spec == "v1.3.1:" + pilot.artifact:
            return pilot.release
        if spec.endswith(":" + contract.PRINT_DESIGN):
            return (firmware.REPO_ROOT / contract.PRINT_DESIGN).read_bytes().replace(b"\r\n", b"\n")
        return pilot.git_bytes(repo, spec)
    def remote_source(repo, spec):
        if fault == "wrong-design" and spec.endswith(":" + contract.PRINT_DESIGN):
            return b"unreviewed"
        return read_source(repo, spec)
    monkeypatch.setattr(firmware, "_git_text", lambda *args: "e"*40)
    monkeypatch.setattr(firmware, "_git_bytes", lambda repo, spec: read_source(pilot.dev, spec))
    monkeypatch.setitem(pilot.worker, "git_bytes", remote_source)
    for key, value in {
        "PRINT_BINDING": str(pilot.config), "PRINT_CHECKOUT": str(pilot.dev),
        "PRINT_PYTHON": sys.executable, "LC001_UART": str(pilot.port),
    }.items():
        monkeypatch.setitem(pilot.worker, key, value)
    monkeypatch.setattr(printing, "PRINT_STORE", pilot.payload["development_store_id"])
    def geometry(root):
        if fault == "geometry":
            raise ValueError("geometry changed")
        return {}
    monkeypatch.setattr(printing, "geometry", geometry)
    monkeypatch.setattr(printing, "desktop_environment", lambda: {})
    monkeypatch.setattr(service_motion.hil, "hil_clock", control.hil_clock)
    monkeypatch.setattr(service_motion.hil, "hil_boot_id", control.hil_boot_id)
    monkeypatch.setitem(sys.modules, "service_motion", service_motion)
    gates = []
    def gate(db, session, run, stage):
        gates.append(stage)
        service_motion.open_gate(db, session, run, stage, 120)
        nonce, = db.execute("SELECT nonce FROM motion_2019_gates WHERE session=? AND stage=?", (session, stage)).fetchone()
        service_motion.answer_gate(db, session, run, stage, nonce, stage != f"print-{fault}")
        return service_motion.gate_receipt(db, session, stage)
    monkeypatch.setattr(service_motion, "wait_for_operator", gate)
    def app(owner, request, config, state, folder):
        assert state.role == "development" and state.payload["flash_transaction_id"] == owner.id == session
        assert gates == ["print-fixture"] and folder.is_dir() and pilot.dispatched == [pilot.candidate]
        with pytest.raises(control.HilMachineBusy), control.hil_machine_lock(pilot.root / "control", shared=True):
            pytest.fail("second writer entered")
        if fault == "app":
            raise ValueError("app crashed")
        return {"status": "passed"}
    monkeypatch.setattr(printing, "launch", app)
    expiry = (datetime.now(timezone.utc) + timedelta(minutes=40)).isoformat()
    code, receipt, result = pilot.attempt("--action", "attended-print", "--workflow-config", contract.PRINT_BINDING,
        "--candidate-commit", pilot.commit,
        "--attended-print-id", session, "--attended-confirmation", contract.ATTENDED_PRINT,
        "--pilot-machine-uuid", pilot.uuid, "--execute", "--bench-mode", "--pilot-expires-utc", expiry)
    remote = result["remote_roundtrip"]
    assert (code == 0) == (fault is None), remote
    if fault in ("geometry", "wrong-design"):
        assert not pilot.dispatched and not gates
        return
    assert gates == ["print-fixture", "print-recovery"]
    if fault == "recovery":
        assert pilot.dispatched == [pilot.candidate] and "leave" not in bench[0]
        assert control.hil_lookup(pilot.root / "control", session)["state"] == "recovery-required"
    else:
        assert pilot.dispatched == [pilot.candidate, pilot.release]
        assert remote["final_evidence_verified"] and remote["final_firmware_role"] == "released"
        assert remote["stages"][-1]["safe_validation"]["result_count"] == 30
    with pytest.raises(RuntimeError, match="already claimed"):
        pilot.dispatch(request=pilot.last_request)
    if fault == "recovery":
        monkeypatch.setattr(firmware, "_git_text", lambda *unused: pilot.commit)
        def blob(repo, ref):
            name = ref.split(":", 1)[1]
            return pilot.candidate if name == pilot.artifact else (firmware.REPO_ROOT / name).read_text(encoding="utf-8").encode()
        monkeypatch.setattr(firmware, "_git_bytes", blob)
        args = ["--action", "restore-released", "--bench-mode", "--recovery-of", str(receipt),
                "--pilot-expires-utc", expiry, "--execute"]
        assert firmware.main(["--pi-host", "offline.invalid", "--released-tag", "v1.3.1", *args,
                              "--attended-confirmation", contract.RECOVER_2019]) == 1
        assert pilot.dispatched == [pilot.candidate]
        code, _, restored = pilot.attempt(*args, "--attended-confirmation", contract.PRINT_RECOVERY)
        assert code == 0, restored.get("remote_roundtrip", {}).get("failure", restored)
        assert pilot.dispatched == [pilot.candidate, pilot.release]
        assert restored["remote_roundtrip"]["final_evidence_verified"]


@pytest.mark.parametrize("fault", ["pid", "parent", "auth", "token", "closed", "expires", "boot", "revoked", None])
def test_one_app_pid_and_live_session_required(tmp_path, monkeypatch, fault):
    session = str(uuid4())
    auth = tmp_path / "auth.json"
    auth.write_bytes(b"bound authorization")
    monkeypatch.setattr(control, "hil_boot_id", lambda: "boot")
    monkeypatch.setattr(control, "hil_clock", lambda: 100)
    with closing(sqlite3.connect(":memory:")) as db:
        db.execute("CREATE TABLE sessions(id TEXT,state TEXT,close_requested INT,boot TEXT,expires REAL)")
        db.execute("INSERT INTO sessions VALUES(?,?,?,?,?)", (session, "closing" if fault == "closed" else "open",
                   fault == "revoked", "previous" if fault == "boot" else "boot", 700 if fault == "expires" else 800))
        printing.register(db, session, "private", 15, auth)
        if fault == "auth":
            auth.write_bytes(b"replaced")
        args = (db, session, "copied" if fault == "token" else "private", 99 if fault == "pid" else 15,
                1 if fault == "parent" else os.getpid(), auth)
        if fault is None:
            printing.claim(*args)
        with pytest.raises(control.HilMachineBusy):
            printing.claim(*args)
        assert db.execute("SELECT claimed FROM operator_print_apps").fetchone() == (int(fault is None),)


def test_regular_login_cannot_use_print_environment_to_open_the_app(monkeypatch):
    import App
    monkeypatch.setenv(printing.SESSION_ENV, str(uuid4()))
    monkeypatch.setattr(App, "run_application", lambda: pytest.fail("unauthorized window"))
    assert App.main() == App.EXIT_RECOVERY_REQUIRED


@pytest.mark.parametrize("home", [False, True])
def test_launch_through_development_bootstrap_consumes_registered_child(tmp_path, monkeypatch, home):
    from tools import operator_home
    from tools import firmware_state
    from test_machine_data_development import _prepare
    _, root, store = _prepare(tmp_path)
    (root / "development_runtime/experiments").mkdir(parents=True)
    folder = tmp_path / ("operator-home" if home else "session-files")
    folder.mkdir()
    session, commit = str(uuid4()), "b" * 40
    payload = dict(machine_id="LC-001", flash_transaction_id=session, role="development", source_commit=commit,
                   artifact_sha256=contract.EXIT_REVIEW_BUILD[0] if home else contract.PRINT_IMAGE, safe_evidence_sha256="e" * 64)
    path = tmp_path / "firmware.json"
    path.write_text(json.dumps(payload))
    state = firmware_state.FirmwareState(path, printing.digest(path), payload)
    if home:
        monkeypatch.setattr(printing.contract, "HOME_STORE", store.store_id)
        monkeypatch.setattr(printing.contract, "HOME_PARENT", "a"*40)
        monkeypatch.setattr(printing.contract, "check_home_request", lambda request: None)
        monkeypatch.setattr(operator_home, "fixture", lambda root: {})
        monkeypatch.setattr(operator_home, "outcome", lambda path, key: {"home": True})
    monkeypatch.setattr(printing, "CHECKOUT", launcher.REPO_ROOT)
    monkeypatch.setattr(printing, "PRINT_STORE", store.store_id)
    monkeypatch.setattr(printing, "geometry", lambda root: {"Locations.json": "fixture"})
    monkeypatch.setattr(printing, "desktop_environment", lambda: {"QT_QPA_PLATFORM": "offscreen"})
    monkeypatch.setattr(printing, "completed_experiment", lambda *args: {"planned_wells": 96})
    monkeypatch.setattr(printing, "stop_group", lambda child: None)
    monkeypatch.setattr(control, "hil_control_root", lambda: tmp_path)
    monkeypatch.setattr(control, "hil_boot_id", lambda: "boot")
    monkeypatch.setattr(control, "hil_clock", lambda: 100.0)
    monkeypatch.setitem(sys.modules, "pwd", SimpleNamespace(getpwnam=lambda _: SimpleNamespace(pw_uid=1000)))
    monkeypatch.setitem(sys.modules, "grp", SimpleNamespace(getgrnam=lambda _: SimpleNamespace(gr_gid=1001)))
    monkeypatch.setattr(os, "getuid", lambda: 1000, raising=False)
    monkeypatch.setattr(os, "getegid", lambda: 1001, raising=False)
    monkeypatch.setattr(printing.ctypes, "CDLL", lambda *a, **kw: SimpleNamespace(prctl=lambda *args: 0))
    monkeypatch.setattr(printing, "signal", SimpleNamespace(SIGUSR1=10, signal=lambda *args: None))
    monkeypatch.setattr(printing.subprocess, "check_output", lambda args, **kw: commit if "rev-parse" in args else b"")
    parent, child_pid = os.getpid(), 347
    observed = []
    class Child:
        pid = child_pid
        returncode = None
        def __init__(self, command, **kwargs):
            self.command = command
            self.env = kwargs["env"]
            assert kwargs["start_new_session"] and "--no-new-privs" in command
            class Pipe(io.BytesIO):
                def close(self):
                    pass
            self.stdin = Pipe()
        def poll(self):
            self.stdin.seek(0)
            with monkeypatch.context() as child:
                child.setattr(sys, "stdin", SimpleNamespace(buffer=self.stdin))
                child.setattr(os, "environ", self.env)
                child.setattr(os, "getpid", lambda: child_pid)
                child.setattr(os, "getppid", lambda: parent)
                def enter_app(python, args, env):
                    assert args[-1] == str(launcher.UI_ROOT / "App.py")
                    assert env["LABCRAFT_MACHINE_DATA_ROOT"] == str(root)
                    child.setattr(os, "environ", env)
                    stop = printing.admit_app(launcher.REPO_ROOT)
                    assert stop() is False
                    if home:
                        assert stop.home == (session, folder / "home.jsonl")
                        stop.home[1].write_text("stand-in for the app trace")
                    else:
                        assert not hasattr(stop, "home")
                        stop.water.write_text('{"events": [], "limit_reached": false}')
                    observed.append("admitted")
                    raise SystemExit(0)
                child.setattr(os, "execve", enter_app)
                with pytest.raises(SystemExit) as exit:
                    launcher.main(self.command[self.command.index("--enable-hardware"):])
                self.returncode = exit.value.code
            return self.returncode
    monkeypatch.setattr(printing.subprocess, "Popen", Child)
    with closing(sqlite3.connect(tmp_path / "sessions.sqlite")) as db:
        db.execute("CREATE TABLE sessions(id TEXT,state TEXT,close_requested INT,boot TEXT,expires REAL)")
        db.execute("INSERT INTO sessions VALUES(?, 'open', 0, 'boot', 2000)", (session,))
        owner = SimpleNamespace(id=session, conn=db, release=["c" * 40, "d" * 64], closing=lambda: False)
        req = dict(development_repo=str(launcher.REPO_ROOT), expected_commit=commit, operator="operator",
                   shared_python=sys.executable, attended_confirmation=contract.ATTENDED_PRINT)
        if home:
            req.update(action="attended-home", attended_confirmation=contract.ATTENDED_HOME)
        result = printing.launch(owner, req, dict(development_store_id=store.store_id,
            development_machine_data_root=str(root)), state, folder)
    assert observed == ["admitted"] and result["pid"] == child_pid


def test_expiry_disables_operator_input_and_uses_normal_mcu_shutdown(qapp, monkeypatch):
    from PySide6.QtCore import QTimer
    events = []
    components = SimpleNamespace(view=SimpleNamespace(setEnabled=lambda enabled: events.append(enabled)),
                                 machine=SimpleNamespace(disconnect_board=lambda: events.append("GOODBYE")))
    monkeypatch.setattr(QTimer, "singleShot", lambda ms, fn: events.append(ms))
    printing.watch_app_session(qapp, components, lambda: True)
    assert events == [False, 6000, "GOODBYE"]


def test_uncertain_transfer_blocks_print_fixture(tmp_path):
    metadata = tmp_path / "machines" / contract.LC001_MACHINE_UUID / "metadata"
    metadata.mkdir(parents=True)
    (metadata / "rack-transfer.pending").touch()
    with pytest.raises(ValueError, match="Unresolved rack"):
        printing.geometry(tmp_path)
