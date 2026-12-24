"""Single visible app admitted by the LC-001 Pi session owner."""
from contextlib import closing
import ctypes
import hashlib
import json
import os
from pathlib import Path
import secrets
import signal
import sqlite3
import subprocess
import sys
import time

from tools import hil_pilot_contract as contract, pi_hil_session as hil


SESSION_ENV = "LABCRAFT_OPERATOR_PRINT_SESSION"
CHECKOUT = Path(contract.PRINT_CHECKOUT)
RELEASE_STORE = Path("/home/labcraft/.local/share/LabCraft/LabCraft Printer/machine-data")
PRINT_STORE = "8cbc071b-990c-48be-a4a4-529184385d59"
FIXTURE_SHA256 = "3c0d54a45eea4b80124f8cfaa647b0f7be7eeb1e90bf646ac21f104ede762da5"


class AppCleanupUnverified(RuntimeError):
    pass


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def geometry(root, released=RELEASE_STORE):
    config = Path("machines") / contract.LC001_MACHINE_UUID / "config"
    result = {}
    for name in ("Locations.json", "Plates.json", "Obstacles.json", "Settings.json", "RegulatorProfiles.json"):
        result[name] = digest(root / config / name)
        if result[name] != digest(released / config / name):
            raise ValueError(f"Released and development fixture settings differ: {name}")
    if hashlib.sha256(bytes.fromhex("".join(result.values()))).hexdigest() != FIXTURE_SHA256:
        raise ValueError("Fixture settings changed since the released geometry was verified")
    return result


def register(db, session, token, pid, authorization):
    with db:
        db.execute("""CREATE TABLE IF NOT EXISTS operator_print_apps (
            session TEXT PRIMARY KEY, token TEXT NOT NULL, owner INTEGER NOT NULL,
            child INTEGER NOT NULL, authorization TEXT NOT NULL, claimed INTEGER NOT NULL DEFAULT 0)""")
        db.execute("INSERT INTO operator_print_apps(session,token,owner,child,authorization) VALUES(?,?,?,?,?)",
                   (session, hil.hil_digest(token), os.getpid(), pid, digest(authorization)))


def claim(db, session, token, pid, parent, authorization):
    # Do not consume another child's permit. Serialize claim with close/revocation.
    with db:
        db.execute("BEGIN IMMEDIATE")
        now = hil.hil_clock()
        changed = db.execute("""UPDATE operator_print_apps SET claimed=1 WHERE session=? AND token=?
            AND owner=? AND child=? AND authorization=? AND claimed=0 AND EXISTS (
              SELECT 1 FROM sessions WHERE id=? AND state='open' AND close_requested=0
                AND boot=? AND expires>? )""", (session, hil.hil_digest(token), parent, pid,
                digest(authorization), session, hil.hil_boot_id(), now + 600))
        if changed.rowcount != 1:
            raise hil.HilMachineBusy("Operator app permit missing, expired or spent")
        return db.execute("SELECT expires FROM sessions WHERE id=?", (session,)).fetchone()[0] - 600


def admit_app(checkout):
    try:
        import grp
        import pwd
        from MachineDataDevelopment import development_launch_from_environment
        if (checkout.resolve() != CHECKOUT or os.getuid() != pwd.getpwnam("labcraft").pw_uid
                or os.getegid() != grp.getgrnam("labcraft-hil").gr_gid):
            raise ValueError("Expected the LC-001 development app and bench credential")
        # A dead Pi owner requests the same bounded GOODBYE as expiry. Windows is an observer.
        parent = os.getppid()
        stop = False
        def request_stop(*_):
            nonlocal stop
            stop = True
        signal.signal(signal.SIGUSR1, request_stop)
        if parent <= 1 or ctypes.CDLL(None, use_errno=True).prctl(1, signal.SIGUSR1, 0, 0, 0) != 0:
            raise ValueError("Local session owner unavailable")
        session = os.environ.pop(SESSION_ENV)
        auth = Path(os.environ["LABCRAFT_DEVELOPMENT_HARDWARE_AUTHORIZATION"])
        root = Path(os.environ["LABCRAFT_MACHINE_DATA_ROOT"])
        launch = development_launch_from_environment(root, os.environ)
        payload = json.loads(auth.read_bytes())
        state = json.loads(Path(payload["firmware_state_path"]).read_bytes())
        home = payload.get("firmware_artifact_sha256") == contract.EXIT_REVIEW_BUILD[0]
        if home and (not contract.HOME_PARENT or auth.parent.name != "operator-home"
                     or state["source_commit"] != payload["expected_commit"]):
            raise ValueError("Unreviewed Home app or session")
        git = ["git", "-C", str(checkout)]
        if (not launch or not launch.hardware_enabled or launch.store.store_id != (contract.HOME_STORE if home else PRINT_STORE)
                or payload["firmware_role"] != "development" or payload["firmware_artifact_sha256"] != (contract.EXIT_REVIEW_BUILD[0] if home else contract.PRINT_IMAGE)
                or state["flash_transaction_id"] != session or state["machine_id"] != "LC-001"
                or subprocess.check_output([*git, "rev-parse", "HEAD"], text=True).strip() != payload["expected_commit"]
                or subprocess.check_output([*git, "branch", "--show-current"]).strip()
                or subprocess.check_output([*git, "status", "--porcelain"]).strip()
                or os.getppid() != parent):
            raise ValueError("Operator, firmware or store binding differs")
        token = sys.stdin.buffer.readline(66)
        if len(token) != 65 or token[-1:] != b"\n":
            raise ValueError("Expected a one-use owner pipe")
        db_path = hil.hil_control_root() / "sessions.sqlite"
        with closing(sqlite3.connect(db_path.as_uri() + "?mode=rw", uri=True)) as db:
            cutoff = claim(db, session, token[:-1].decode("ascii"), os.getpid(), parent, auth)
        def expired():
            return stop or hil.hil_clock() >= cutoff
        if home:
            expired.home = (session, auth.parent / "home.jsonl")
        return expired
    except Exception as exc:
        raise hil.HilMachineBusy(f"Operator app refused: {exc}") from exc


def desktop_environment():
    runtime = Path(f"/run/user/{os.getuid()}")
    env = {"XDG_RUNTIME_DIR": str(runtime), "DBUS_SESSION_BUS_ADDRESS": f"unix:path={runtime}/bus"}
    wayland = sorted(path for path in runtime.glob("wayland-*") if path.is_socket())
    if wayland:
        return dict(env, WAYLAND_DISPLAY=wayland[0].name, DISPLAY=":0", QT_QPA_PLATFORM="wayland;xcb")
    if Path("/tmp/.X11-unix/X0").is_socket():
        return dict(env, DISPLAY=":0", QT_QPA_PLATFORM="xcb")
    raise ValueError("The operator desktop is unavailable")


def group_exists(pid):
    try:
        os.killpg(pid, 0)
        return True
    except ProcessLookupError:
        return False


def watch_app_session(app, components, must_stop):
    from PySide6.QtCore import QTimer
    if getattr(must_stop, "home", None):
        from tools.operator_home import HomeTrial
        session, path = must_stop.home
        trial = HomeTrial(components.machine, session, path, must_stop)
        app.aboutToQuit.connect(trial.finish)
        trial.bind_window(components)
    timer = QTimer(app)
    def check():
        if getattr(must_stop, "home", None):
            message = "LC-001 operator Home only | " + trial.instruction()
            if components.view.windowTitle() != message:
                components.view.setWindowTitle(message)
                components.view.statusBar().showMessage(message)
        if must_stop():
            timer.stop()
            components.view.setEnabled(False)
            # Block further dispatch and send the normal high-priority MCU GOODBYE.
            # The operator independently establishes the physical state before DFU.
            QTimer.singleShot(6000, app.quit)
            components.machine.disconnect_board()
    timer.timeout.connect(check)
    timer.start(200)
    check()


def stop_group(child):
    for sig in (signal.SIGTERM, signal.SIGKILL):
        if not group_exists(child.pid):
            return
        try:
            os.killpg(child.pid, sig)
        except ProcessLookupError:
            return
        until = time.monotonic() + 5
        while time.monotonic() < until:
            child.poll()
            if not group_exists(child.pid):
                return
            time.sleep(0.1)
    raise AppCleanupUnverified("Operator app process group still exists")


def completed_experiment(experiments, existing):
    from ExecutionCalibrationStore import load_execution_calibrations
    from ExecutionPlan import ExecutionPlanState, load_execution_plan
    completed = []
    for directory in sorted(set(experiments.iterdir()) - existing):
        plan_path = directory / "execution_plan.json"
        if directory.is_symlink() or not plan_path.is_file():
            continue
        plan = load_execution_plan(plan_path)
        if plan.state != ExecutionPlanState.COMPLETED:
            continue
        calibrations = load_execution_calibrations(directory / "execution_calibrations.json")
        if calibrations.plan_id != plan.plan_id or not calibrations.records:
            raise ValueError("Completed array has no matching applied head calibration")
        files = ("experiment_design.json", "execution_plan.json", "execution_calibrations.json", "progress.json")
        completed.append(dict(experiment=directory.name, plan_id=plan.plan_id, planned_wells=len(plan.wells),
                              calibration_records=sorted(calibrations.records),
                              sha256={name: digest(directory / name) for name in files}))
    if len(completed) != 1:
        raise ValueError(f"Expected one newly completed calibrated array, observed {len(completed)}")
    return completed[0]


def launch(owner, request, config, state, folder):
    from DevelopmentHardwareAuthorization import create_authorization, ATTENDED_CONFIRMATION, CLEAR_ENVELOPE_CONFIRMATION
    from tools import firmware_state
    root = Path(config["development_machine_data_root"])
    repo = Path(request["development_repo"])
    home = request.get("action") == "attended-home"
    if (repo != CHECKOUT or owner.closing() or request.get("action", "attended-print") not in ("attended-home", "attended-print")
            or config["development_store_id"] != (contract.HOME_STORE if home else PRINT_STORE)
            or request["attended_confirmation"] != (contract.ATTENDED_HOME if home else contract.ATTENDED_PRINT)):
        raise ValueError("Unexpected operator app grant")
    if home:
        from tools import operator_home
        contract.check_home_request(request)
        settings = operator_home.fixture(root)
    else:
        settings = geometry(root)
        experiments = root / "development_runtime/experiments"
        existing = set(experiments.iterdir())
    compatibility = firmware_state.require_hardware_compatible(state, machine_id="LC-001",
        development_commit=request["expected_commit"], development_artifact_sha256=contract.EXIT_REVIEW_BUILD[0] if home else contract.PRINT_IMAGE,
        released_artifact_sha256=owner.release[1])
    auth = create_authorization(folder / "authorization.json", operator=request["operator"],
        expected_commit=request["expected_commit"], development_store_id=config["development_store_id"],
        development_machine_data_root=root, firmware_state_path=state.path,
        firmware_compatibility=dict(compatibility, released_artifact_sha256=owner.release[1]))
    command = ["/usr/bin/setpriv", "--no-new-privs", "--", request["shared_python"], "-B",
               str(repo / "tools/run_development_app.py"), "--enable-hardware", "--machine-data-root", str(root),
               "--operator", request["operator"], "--expected-commit", request["expected_commit"],
               "--hardware-authorization", str(auth), "--hardware-confirmation", ATTENDED_CONFIRMATION,
               "--clear-envelope-confirmation", CLEAR_ENVELOPE_CONFIRMATION]
    env = dict(os.environ, **desktop_environment(), PYTHONDONTWRITEBYTECODE="1")
    env[SESSION_ENV] = owner.id
    env.pop("LABCRAFT_DFU_PERMIT", None)
    log_path = folder / "app.log"
    with log_path.open("xb") as log:
        child = subprocess.Popen(command, cwd=repo, env=env, stdin=subprocess.PIPE, stdout=log,
                                 stderr=subprocess.STDOUT, start_new_session=True)
        try:
            token = secrets.token_hex(32)
            register(owner.conn, owner.id, token, child.pid, auth)
            with child.stdin:
                child.stdin.write(token.encode("ascii") + b"\n")
            while child.poll() is None:
                if owner.closing():
                    child.send_signal(signal.SIGUSR1)
                    try:
                        child.wait(timeout=8)
                    except subprocess.TimeoutExpired:
                        pass
                    raise ValueError("App session revoked or time reserved for recovery")
                time.sleep(0.2)
            claimed, = owner.conn.execute("SELECT claimed FROM operator_print_apps WHERE session=?", (owner.id,)).fetchone()
            if not claimed or child.returncode:
                raise ValueError(f"Operator app failed to complete its admitted launch (exit {child.returncode})")
        finally:
            child.stdin.close()
            try:
                stop_group(child)
            except OSError as exc:
                raise AppCleanupUnverified("Unable to verify app group exit") from exc
    if home:
        trace = folder / "home.jsonl"
        observed = operator_home.outcome(trace, owner.id)
        if operator_home.fixture(root) != settings:
            raise ValueError("Home fixture changed")
        return dict(status="passed", controller=observed, trace_path=str(trace), trace_sha256=digest(trace),
                    pid=child.pid, log_path=str(log_path), log_sha256=digest(log_path),
                    store_id=contract.HOME_STORE, fixture_sha256=settings)
    return dict(status="passed", experiment=completed_experiment(experiments, existing),
                pid=child.pid, log_path=str(log_path), log_sha256=digest(log_path),
                store_id=PRINT_STORE, fixture_sha256=settings)
