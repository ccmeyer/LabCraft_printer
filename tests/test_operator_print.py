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


@pytest.fixture
def print_candidate(pilot, bench, monkeypatch):
    monkeypatch.setattr(firmware, "_git_text", lambda *args: pilot.commit)
    for key, value in {
        "PRINT_IMAGE": hashlib.sha256(pilot.candidate).hexdigest(),
        "INHIBITED_RELEASE": hashlib.sha256(pilot.release).hexdigest(),
        "INHIBITED_TAG_COMMIT": pilot.provenance(None, head=pilot.commit, released_tag=pilot.tag)["released"]["tag_commit"],
    }.items():
        monkeypatch.setattr(contract, key, value)
        monkeypatch.setitem(pilot.worker, key, value)
    return ["--action", "attended-print", "--candidate-commit", pilot.commit, "--workflow-config", contract.PRINT_BINDING,
            "--attended-print-id", str(uuid4()), "--pilot-machine-uuid", pilot.uuid, "--bench-mode"]


@pytest.mark.parametrize("fault", [None, "commit", "fixture", "candidate", "release"])
def test_water96_preview_and_execution_refuse_mismatches_before_ssh(
    pilot, print_candidate, monkeypatch, capsys, fault,
):
    def no_ssh(**kwargs):
        pytest.fail("Print binding must be checked before Pi access")
    monkeypatch.setattr(firmware.workflow, "collect_remote_state", no_ssh)
    args = ["--pi-host", "offline.invalid", "--output-root", str(pilot.root), "--released-tag", pilot.tag,
            *print_candidate]
    if fault == "commit":
        args[args.index("--candidate-commit") + 1] = "f" * 40
    elif fault == "fixture":
        args[args.index("--workflow-config") + 1] = firmware.workflow.DEFAULT_WORKFLOW_CONFIG
    elif fault == "candidate":
        monkeypatch.setattr(contract, "PRINT_IMAGE", "a" * 64)
    elif fault == "release":
        monkeypatch.setattr(contract, "INHIBITED_RELEASE", "a" * 64)
    capsys.readouterr()
    result = firmware.main([*args, "--dry-run"])
    if not fault:
        plan = json.loads(capsys.readouterr().out)
        assert result == 0 and plan["candidates"][0]["sha256"] == contract.PRINT_IMAGE
        assert plan["release"] == "v1.3.1" and plan["release_sha256"] == contract.INHIBITED_RELEASE
        return
    assert result == 1
    expiry = (datetime.now(timezone.utc) + timedelta(minutes=40)).isoformat()
    assert firmware.main([*args, "--execute", "--pilot-expires-utc", expiry,
                          "--attended-confirmation", contract.ATTENDED_PRINT]) == 1


@pytest.mark.parametrize("fault", [None, "store", "geometry", "fixture", "app", "recovery"])
def test_print_session_owns_candidate_app_and_release(pilot, bench, print_candidate, monkeypatch, capsys, fault):
    session = print_candidate[print_candidate.index("--attended-print-id") + 1]
    for key, value in {
        "PRINT_BINDING": str(pilot.config), "PRINT_CHECKOUT": str(pilot.dev),
        "PRINT_PYTHON": sys.executable, "LC001_UART": str(pilot.port),
    }.items():
        monkeypatch.setitem(pilot.worker, key, value)
    if fault != "store":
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
            (folder / "app.log").write_text("Rack Load blocked (slot 1). Partial printer update.\n")
            raise ValueError("app crashed")
        return {"status": "passed"}
    monkeypatch.setattr(printing, "launch", app)
    expiry = (datetime.now(timezone.utc) + timedelta(minutes=40)).isoformat()
    code, receipt, result = pilot.attempt(*print_candidate, "--attended-confirmation", contract.ATTENDED_PRINT,
        "--execute", "--pilot-expires-utc", expiry)
    remote = result["remote_roundtrip"]
    assert (code == 0) == (fault is None), remote
    if fault in {"geometry", "store"}:
        assert ("geometry changed" if fault == "geometry" else "print store differs") in remote["failure"]
        assert not pilot.dispatched and not gates
        return
    assert gates == ["print-fixture", "print-recovery"]
    if fault == "app":
        assert remote["operator_print"]["error"] == "app crashed"
        assert "Partial printer update" in remote["operator_print"]["observation"]["last_rack_refusal"]
        output = capsys.readouterr().out
        assert "Load Water96" in output and "Partial printer update" in output
        assert "app crashed" in output and "Final firmware role: released" in output
    if fault == "recovery":
        assert pilot.dispatched == [pilot.candidate] and "leave" not in bench[0]
        assert control.hil_lookup(pilot.root / "control", session)["state"] == "recovery-required"
    else:
        assert pilot.dispatched == [pilot.candidate, pilot.release]
        assert remote["final_evidence_verified"] and remote["final_firmware_role"] == "released"
        assert remote["stages"][-1]["safe_validation"]["result_count"] == 30
    if fault is None:
        for change in (dict(expected_commit="f" * 40), dict(development_artifact_sha256="a" * 64),
                       dict(released_artifact_sha256="a" * 64), dict(released_tag_commit="f" * 40),
                       dict(attended_confirmation=""), dict(workflow_config="unbound")):
            with pytest.raises(ValueError):
                pilot.worker["session_grant"]({**pilot.last_request, **change})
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


@pytest.mark.parametrize("fault", [None, "stale", "incomplete", "changed", "close-error"])
def test_launch_through_development_bootstrap_consumes_registered_child(tmp_path, monkeypatch, qapp, fault):
    from PySide6.QtCore import QObject, QTimer, Signal
    from tools import firmware_state
    from tools.qualification.hil import pass_capture, water96_design, water96_replay
    from tools.virtual_workflows import array_status
    from test_machine_data_development import _prepare
    _, root, store = _prepare(tmp_path)
    (root / "development_runtime/experiments").mkdir(parents=True)
    folder = tmp_path / "session-files"
    folder.mkdir()
    session, commit = str(uuid4()), "b" * 40
    payload = dict(machine_id="LC-001", flash_transaction_id=session, role="development", source_commit=commit,
                   artifact_sha256=contract.PRINT_IMAGE, safe_evidence_sha256="e" * 64)
    path = tmp_path / "firmware.json"
    path.write_text(json.dumps(payload))
    state = firmware_state.FirmwareState(path, printing.digest(path), payload)
    monkeypatch.setattr(printing, "CHECKOUT", launcher.REPO_ROOT)
    monkeypatch.setattr(printing, "PRINT_STORE", store.store_id)
    monkeypatch.setattr(printing, "geometry", lambda root: {"Locations.json": "fixture"})
    monkeypatch.setattr(printing, "desktop_environment", lambda: {"QT_QPA_PLATFORM": "offscreen"})
    experiment = dict(planned_wells=96, experiment="Water96", plan_id="p", sha256={"progress.json": "first"})
    monkeypatch.setattr(printing, "completed_experiment", lambda *args: experiment)
    monkeypatch.setattr(printing, "stop_group", lambda child: observed.append("group exited"))
    trace = folder / "water96.jsonl"
    if fault == "stale":
        trace.write_bytes(b"existing")

    class App(QObject):
        aboutToQuit = Signal()

    def attach(controller, path):
        assert controller is components.controller and path.parent == folder
        observed.append("attached")

        def close():
            # An end row can be readable even when the last flush or close failed.
            path.write_bytes(b'{"kind":"end"}\n')
            observed.append("closed")

        return SimpleNamespace(close=close, error="OSError" if fault == "close-error" else None)

    def replay(path, directory):
        assert observed == ["admitted", "installed", "attached", "sampled", "closed", "group exited"]
        assert path == trace and path.is_file() and directory == root / "development_runtime/experiments/Water96"
        if fault == "incomplete":
            raise ValueError("incomplete trace")
        return dict(experiment, status="passed", credits=96,
                    sha256={"progress.json": "later"} if fault == "changed" else experiment["sha256"])

    def install(view):
        assert view is components.view
        observed.append("installed")
        return SimpleNamespace(text=lambda: "Load Water96")

    def snapshot(context):
        assert context is components
        observed.append("sampled")
        return {"connected": True}

    components = SimpleNamespace(controller=object(), view=object())
    monkeypatch.setattr(water96_design, "install_water96", install)
    monkeypatch.setattr(array_status, "snapshot", snapshot)
    monkeypatch.setattr(pass_capture, "attach_capture", attach)
    monkeypatch.setattr(water96_replay, "replay_water96", replay)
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
                    admitted = printing.admit_app(launcher.REPO_ROOT)
                    assert admitted() is False
                    observed.append("admitted")
                    app = App()
                    printing.watch_app_session(app, components, admitted)
                    timer = app.findChild(QTimer)
                    assert timer.isActive()
                    timer.timeout.emit()
                    timer.timeout.emit()  # No second sample in a single event turn.
                    app.aboutToQuit.emit()
                    assert not timer.isActive()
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
        config = dict(development_store_id=store.store_id, development_machine_data_root=str(root))
        if fault:
            reasons = {"stale": "fresh session trace", "incomplete": "incomplete trace",
                       "close-error": "trace did not close", "changed": "differs"}
            with pytest.raises(ValueError, match=reasons[fault]):
                printing.launch(owner, req, config, state, folder)
            if fault == "stale":
                assert not observed and trace.read_bytes() == b"existing"
            if fault == "close-error":
                assert not trace.exists() and (folder / "water96.partial").is_file()
            return
        result = printing.launch(owner, req, config, state, folder)
    assert result["pid"] == child_pid and result["trace_path"] == str(trace)
    assert result["water96"]["credits"] == 96


def test_operator_status_reads_only_matching_open_session(tmp_path, monkeypatch, capsys):
    """Exercise the actual SSH payload against an offline journal and an incomplete log."""
    import subprocess

    session = str(uuid4())
    digest = "b" * 64
    root = tmp_path / "hil-control"
    root.mkdir()
    db_path = root / "sessions.sqlite"
    with closing(sqlite3.connect(db_path)) as db, db:
        db.execute("CREATE TABLE sessions(id, state, report, binding, boot, expires, close_requested)")
        db.execute("INSERT INTO sessions VALUES(?, 'open', NULL, ?, 'boot', 8000, 0)", (session, digest))
        db.execute("CREATE TABLE requests(id, kind, state, started, completed, session)")
    folder = tmp_path / "firmware-sessions" / session / "operator-print"
    folder.mkdir(parents=True)
    log = folder / "app.log"
    log.write_bytes(b"Unrelated app output\n" * 6000 + b'Water96 status {"connected":true}\n'
                    b'Rack Load blocked (slot 1). Busy.\nWater96 status {"truncated":')
    original = tmp_path / "roundtrip.json"
    receipt = dict(schema_name=firmware.SCHEMA_NAME, pi_target=["labcraft", "offline.invalid"],
                   transaction_id=session, action="attended-print", motion_grant_sha256=digest)
    original.write_text(json.dumps(receipt))
    before = db_path.read_bytes(), log.read_bytes(), original.read_bytes()
    run = subprocess.run

    def ssh(args, *, input, **options):
        assert args[0] == "ssh" and args[-1] == session
        source = input.replace("root = hil_control_root()", f"root = Path({str(root)!r})")
        return run([sys.executable, "-B", "-S", "-", session], input=source, **options)

    monkeypatch.setattr(firmware.subprocess, "run", ssh)
    capsys.readouterr()
    command = ["--pi-host", "offline.invalid", "--status-of", str(original)]
    assert firmware.main(command) == 0
    status = json.loads(capsys.readouterr().out)
    assert status["report"] is None and status["state"] == "open"
    assert status["observation"] == dict(app={"connected": True}, last_rack_refusal="Rack Load blocked (slot 1). Busy.")
    assert before == (db_path.read_bytes(), log.read_bytes(), original.read_bytes())
    log.write_bytes(b'Water96 status {"connected":true,"last_rack_refusal":"Busy."}\n')
    assert firmware.main(command) == 0
    assert json.loads(capsys.readouterr().out)["observation"]["last_rack_refusal"] == "Busy."
    original.write_text(json.dumps(dict(receipt, motion_grant_sha256="a" * 64)))
    assert firmware.main(command) == 1
    assert "Busy" not in capsys.readouterr().out


def test_expiry_disables_operator_input_and_uses_normal_mcu_shutdown(qapp, monkeypatch):
    from PySide6.QtCore import QTimer
    events = []
    components = SimpleNamespace(view=SimpleNamespace(setEnabled=lambda enabled: events.append(enabled)),
                                 machine=SimpleNamespace(disconnect_board=lambda: events.append("GOODBYE")))
    monkeypatch.setattr(QTimer, "singleShot", lambda ms, fn: events.append(ms))
    printing.watch_app_session(qapp, components, lambda: True)
    assert events == [False, 6000, "GOODBYE"]


@pytest.mark.parametrize("fault", [None, "old", "active", "missing-calibration", "wrong-plan"])
def test_new_calibrated_completed_experiment_required(tmp_path, monkeypatch, fault):
    import ExecutionCalibrationStore as store
    import ExecutionPlan as plans
    directory = tmp_path / "familiar-array"
    directory.mkdir()
    for name in ("execution_plan.json", "execution_calibrations.json", "experiment_design.json", "progress.json"):
        (directory / name).write_bytes(b"observed")
    state = plans.ExecutionPlanState.ACTIVE if fault == "active" else plans.ExecutionPlanState.COMPLETED
    monkeypatch.setattr(plans, "load_execution_plan", lambda path: SimpleNamespace(
        plan_id="current", state=state, wells=["A1", "A2"]))
    monkeypatch.setattr(store, "load_execution_calibrations", lambda path: SimpleNamespace(
        plan_id="old" if fault == "wrong-plan" else "current", records={} if fault == "missing-calibration" else {"head-1": {}}))
    if fault:
        with pytest.raises(ValueError):
            printing.completed_experiment(tmp_path, {directory} if fault == "old" else set())
    else:
        report = printing.completed_experiment(tmp_path, set())
        assert (report["planned_wells"], report["calibration_records"]) == (2, ["head-1"])
