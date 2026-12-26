"""Single visible app admitted by the LC-001 Pi session owner."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, suppress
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
import threading
import time

from tools import hil_pilot_contract as contract, pi_hil_session as hil
from tools.operator_print_status import recent_observation


SESSION_ENV = "LABCRAFT_OPERATOR_PRINT_SESSION"
SCOPE_ENV = "LABCRAFT_WATER96_ACTION"
DIAGNOSTICS_ENV = "LABCRAFT_ARRAY_DIAGNOSTICS"
WATER_TRACE = "water96.jsonl"
TELEMETRY = "telemetry.jsonl"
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


def _app_token(action, token, array_diagnostics):
    return hil.hil_digest([action, token] if array_diagnostics is None else [action, token, array_diagnostics])


def _check_mode(action, mode):
    allowed = ("passive", "checkpoints") if action == "attended-array" else (None,)
    if mode not in allowed:
        raise ValueError("Invalid Water96 array diagnostic scope")


def register(db, session, token, pid, authorization, action="attended-print", array_diagnostics=None):
    with db:
        db.execute("""CREATE TABLE IF NOT EXISTS operator_print_apps (
            session TEXT PRIMARY KEY, token TEXT NOT NULL, owner INTEGER NOT NULL,
            child INTEGER NOT NULL, authorization TEXT NOT NULL, claimed INTEGER NOT NULL DEFAULT 0)""")
        db.execute("INSERT INTO operator_print_apps(session,token,owner,child,authorization) VALUES(?,?,?,?,?)",
                   (session, _app_token(action, token, array_diagnostics), os.getpid(), pid, digest(authorization)))
        if action in ("attended-pickup", "attended-calibration", "attended-array"):
            db.execute("""CREATE TABLE IF NOT EXISTS operator_pickup_v1 (
                session TEXT PRIMARY KEY, steps TEXT NOT NULL)""")
            db.execute("INSERT INTO operator_pickup_v1 VALUES(?, '[]')", (session,))


def claim(db, session, token, pid, parent, authorization, action="attended-print", array_diagnostics=None):
    # Do not consume another child's permit. Serialize claim with close/revocation.
    with db:
        db.execute("BEGIN IMMEDIATE")
        now = hil.hil_clock()
        changed = db.execute("""UPDATE operator_print_apps SET claimed=1 WHERE session=? AND token=?
            AND owner=? AND child=? AND authorization=? AND claimed=0 AND EXISTS (
              SELECT 1 FROM sessions WHERE id=? AND state='open' AND close_requested=0
                AND boot=? AND expires>? )""", (session, _app_token(action, token, array_diagnostics), parent, pid,
                digest(authorization), session, hil.hil_boot_id(), now + 600))
        if changed.rowcount != 1:
            raise hil.HilMachineBusy("Operator app permit missing, expired or spent")
        return db.execute("SELECT expires FROM sessions WHERE id=?", (session,)).fetchone()[0] - 600


def pickup_steps(db, session):
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='operator_pickup_v1'").fetchone():
        row = db.execute("SELECT steps FROM operator_pickup_v1 WHERE session=?", (session,)).fetchone()
        if row:
            return json.loads(row[0])
    return []


def _scope(calibration, printing):
    return dict(calibration=calibration, printing=True) if printing else dict(calibration=calibration)


def _rack_hold(db, session, steps, clearance_steps):
    """Read the original journal only. A later observation cannot establish clearance."""
    try:
        if not db.execute("SELECT 1 FROM sessions WHERE id=?", (session,)).fetchone():
            return "unknown"
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='hil_rack_hold_v1'").fetchone():
            if db.execute("SELECT 1 FROM hil_rack_hold_v1 WHERE session!=? AND clearance IS NULL",
                          (session,)).fetchone():
                return "unknown"
            row = db.execute("""SELECT h.binding=s.binding,h.clearance FROM hil_rack_hold_v1 h
                JOIN sessions s ON s.id=h.session WHERE h.session=?""", (session,)).fetchone()
            if row:
                if not row[0]:
                    return "unknown"
                if row[1] is None:
                    return "unresolved"
                return "cleared" if clearance_steps and row[1] == hil.hil_digest(clearance_steps) else "unknown"
    except (sqlite3.Error, TypeError, ValueError):
        return "unknown"
    return "unknown" if any(step.get("stage") == "pickup_requested" for step in steps) else "none"


def failure_report(db, session, action, trial, *, cleanup_unverified=False, interrupted=None):
    """Summarize a failed trial without changing its verdict, trace or recovery authority."""
    printing = action == "attended-array"
    calibration = printing or action == "attended-calibration"
    steps = trial.get("steps", [])
    primary = next((r for r in steps if r.get("stage") in ("refused", "failed")), {})
    secondary = next((r for r in steps if r.get("stage") == "cleanup_failed"), {})
    proven = []
    clearance = boundary = None
    for index, row in enumerate(steps, 1):
        # A protective stop can itself violate the successful sequence. Do not
        # discard earlier evidence or count any subsequent unverified movement.
        try:
            contract.check_pickup(steps[:index], complete=False, **_scope(calibration, printing))
        except (ValueError, KeyError, TypeError):
            break
        stage = row["stage"]
        if stage in ("refused", "parked" if calibration else "returned"):
            clearance = steps[:index]
        if stage not in ("failed", "refused") and "failed" not in proven:
            boundary = stage
        proven.append(stage)
    operation = {"homed": "prepare", "prepared": "pickup", "pickup_requested": "pickup",
                 "held": "calibration" if calibration else "return", "calibrated": "array" if printing else "return",
                 "printed": "return", "returned": "park" if calibration else "shutdown",
                 "parked": "shutdown", "complete": "verification"}.get(boundary, "unknown")
    hold = _rack_hold(db, session, steps, clearance)
    cleanup = ("failed" if secondary or cleanup_unverified else "parked" if "parked" in proven
               else "verified" if "cleanup_verified" in proven else "unverified")
    observed = primary.get("observed") or {}
    recent = trial.get("observation", {}).get("app") or {}
    source = ("failure" if observed and not observed.get("unavailable")
              else "last_status" if recent and not recent.get("unavailable") else "unknown")
    report = dict(operation=operation, primary_failure=primary.get("reason") or interrupted or trial["error"],
                  last_proven_step=next((s for s in reversed(proven) if s != "failed"), None),
                  cleanup=cleanup, rack_hold=hold, observation_source=source,
                  intervention=("Operator inspection required. Keep the hold. No retry, motion or reset pending recovery."
                                if hold in ("unresolved", "unknown") else
                                "Verify app exit, physical clearance and final release status before reuse."))
    if secondary or cleanup_unverified:
        report["cleanup_failure"] = secondary.get("reason") or trial["error"]
    guard = primary.get("guard")
    refusal = guard.get("start_refusal") if isinstance(guard, dict) else None
    if operation == "array" and isinstance(refusal, dict) and isinstance(refusal.get("blocker"), str):
        report["start_blocker"] = refusal["blocker"]
    if operation == "calibration":
        # Only associate the first failure with its own capture. A prior status
        # can describe the last known attempt after a crash, never its outcome.
        imager = primary.get("imager")
        attempts = imager.get("attempts") if isinstance(imager, dict) else None
        if isinstance(attempts, list) and attempts and isinstance(attempts[-1], dict):
            report.update(last_imager_attempt=attempts[-1], imager_source="failure")
        elif recent.get("pickup_step") == "held" and isinstance(recent.get("last_imager_attempt"), dict):
            report.update(last_imager_attempt=recent["last_imager_attempt"], imager_source="last_status")
    if trial.get("app_log_path"):
        partial = Path(trial["app_log_path"]).with_name(WATER_TRACE).with_suffix(".partial")
        try:
            if partial.is_file() and not partial.is_symlink():
                report["partial_trace_path"] = str(partial)
        except OSError:
            report["partial_trace_path"] = None
    return report


def record_pickup(db, session, stage, guard, *, calibration=False, printing=False, **fields):
    """Commit the shared HIL hold before clicking Load. Only a proven boundary clears it."""
    with db:
        db.execute("BEGIN IMMEDIATE")
        now = hil.hil_clock()
        row = db.execute("""SELECT s.binding FROM sessions s JOIN operator_print_apps a ON s.id=a.session
            WHERE s.id=? AND a.claimed=1 AND a.child=? AND a.owner=? AND s.boot=? AND s.state='open'
            AND (? OR (s.close_requested=0 AND s.expires>?))""",
            (session, os.getpid(), os.getppid(), hil.hil_boot_id(), stage in ("failed", "cleanup_failed"), now + 600)).fetchone()
        if not row:
            raise hil.HilMachineBusy("Pickup session expired, revoked or no longer owned")
        steps = pickup_steps(db, session)
        steps.append(dict(stage=stage, boottime_s=now, guard=guard, **fields))
        if stage not in ("failed", "cleanup_failed"):  # Expiry permits only diagnostics.
            contract.check_pickup(steps, complete=False, **_scope(calibration, printing))
        if stage == "pickup_requested":
            hil._require_rack_clear(db)
            db.execute("""CREATE TABLE IF NOT EXISTS hil_rack_hold_v1 (
                session TEXT PRIMARY KEY, binding TEXT NOT NULL, clearance TEXT)""")
            db.execute("INSERT INTO hil_rack_hold_v1(session,binding) VALUES(?,?)", (session, row[0]))
        elif stage in ("parked" if calibration else "returned", "refused"):
            cleared = db.execute("""UPDATE hil_rack_hold_v1 SET clearance=?
                WHERE session=? AND binding=? AND clearance IS NULL""", (hil.hil_digest(steps), session, row[0]))
            if cleared.rowcount != 1:
                raise hil.HilMachineBusy("Pickup clearance does not match the original hold")
        saved = db.execute("UPDATE operator_pickup_v1 SET steps=? WHERE session=?",
                           (json.dumps(steps, allow_nan=False), session))
        if saved.rowcount != 1:
            raise hil.HilMachineBusy("Missing pickup registration")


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
        action = os.environ.pop(SCOPE_ENV)
        mode = os.environ.pop(DIAGNOSTICS_ENV, None)
        _check_mode(action, mode)
        if action not in contract.WATER96_ACTIONS:
            raise ValueError("Unknown Water96 action")
        auth = Path(os.environ["LABCRAFT_DEVELOPMENT_HARDWARE_AUTHORIZATION"])
        root = Path(os.environ["LABCRAFT_MACHINE_DATA_ROOT"])
        launch = development_launch_from_environment(root, os.environ)
        payload = json.loads(auth.read_bytes())
        state = json.loads(Path(payload["firmware_state_path"]).read_bytes())
        git = ["git", "-C", str(checkout)]
        if (not launch or not launch.hardware_enabled or launch.store.store_id != PRINT_STORE
                or payload["firmware_role"] != "development" or payload["firmware_artifact_sha256"] != contract.PRINT_IMAGE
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
        token = token[:-1].decode("ascii")
        printing = action == "attended-array"
        calibration = printing or action == "attended-calibration"
        pickup = calibration or action == "attended-pickup"
        with closing(sqlite3.connect(db_path.as_uri() + "?mode=rw", uri=True)) as db:
            cutoff = claim(db, session, token, os.getpid(), parent, auth, action, mode)
            if pickup:
                binding, = db.execute("SELECT binding FROM sessions WHERE id=?", (session,)).fetchone()

        def must_stop():
            return stop or hil.hil_clock() >= cutoff

        # The owner selected this new folder and registered the authorization above.
        must_stop.trace_path = auth.parent / WATER_TRACE
        must_stop.telemetry_session = session
        must_stop.telemetry_image = payload["firmware_artifact_sha256"]
        must_stop.array_diagnostics = mode
        if pickup:
            journal = db_path.stat()
            expected = (binding, hil.hil_boot_id(), cutoff + 600, parent, os.getpid(),
                        _app_token(action, token, mode), digest(auth))

            def dispatch_guard(app):
                # A gripper confirmation can resume synchronously before the owner polls CloseOf.
                # Recheck at dispatch, never block on a writer or poll on status/idle callbacks.
                # Camera GPIO retries and Qt dispatch share the live permit. Serialize
                # only this short read and close, never hold a lock across hardware I/O.
                reader = sqlite3.connect(db_path.as_uri() + "?mode=ro", uri=True, timeout=0, check_same_thread=False)
                lock = threading.Lock()

                def close_reader():
                    with lock:
                        reader.close()
                app.aboutToQuit.connect(close_reader)

                def revoked():
                    if must_stop():
                        return True
                    try:
                        with lock:
                            row = reader.execute("""SELECT s.binding,s.boot,s.expires,a.owner,a.child,a.token,a.authorization
                                FROM sessions s JOIN operator_print_apps a ON a.session=s.id
                                JOIN operator_pickup_v1 p ON p.session=s.id
                                WHERE s.id=? AND s.state='open' AND s.close_requested=0 AND a.claimed=1""",
                                (session,)).fetchone()
                        if row != expected or os.getppid() != parent or not os.path.samestat(journal, db_path.stat()):
                            request_stop()
                    except (OSError, sqlite3.Error):
                        request_stop()
                    return must_stop()
                return revoked

            def record(stage, guard, **fields):
                with closing(sqlite3.connect(db_path.as_uri() + "?mode=rw", uri=True, timeout=.25)) as db:
                    record_pickup(db, session, stage, guard, calibration=calibration, printing=printing, **fields)
            must_stop.record_pickup = record
            must_stop.dispatch_guard = dispatch_guard
            must_stop.calibration = calibration
            must_stop.printing = printing
            if printing:
                must_stop.experiments = root / "development_runtime/experiments"
                must_stop.existing = set(must_stop.experiments.iterdir())
        return must_stop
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


def _publish(capture, trace):
    """Only a closed, flushed trace may replace the partial file."""
    capture.close()
    if capture.error:
        raise ValueError(f"Water96 trace incomplete ({capture.error})")
    partial = trace.with_suffix(".partial")
    if trace.exists() or trace.is_symlink() or partial.is_symlink():
        raise ValueError("Unexpected Water96 trace path")
    partial.rename(trace)


class _ArrayEvidence:
    """Hold the head until the committed calibration and completed pass have been replayed."""

    def __init__(self, owner, capture):
        self.owner = owner
        self.capture = capture
        self.trace = owner.trace_path
        self.image = self.trace.parent / "droplet.png"
        self.measured = self.replay = None

    def calibrated(self, fields):
        name = calibrated_experiment(self.owner.experiments, self.owner.existing, fields, self.image,
                                     require_sweep=True)
        self.directory = self.owner.experiments / name
        self.measured = fields.copy()

    def verify_array(self):
        """Called by the pickup timer after array shutdown. Never replay on the Qt thread."""
        from tools.qualification.hil.water96_replay import replay_water96

        if self.measured is None:
            raise ValueError("No verified imager measurement")
        if self.replay is None:
            _publish(self.capture, self.trace)
            worker = ThreadPoolExecutor(max_workers=1)
            try:
                self.replay = worker.submit(replay_water96, self.trace, self.directory, measured=self.measured)
            finally:
                worker.shutdown(wait=False)
        if not self.replay.done():
            return False
        self.replay.result()
        return True

    def receipt(self, paused_credits):
        if self.replay is None or not self.replay.done():
            raise ValueError("Water96 replay incomplete")
        evidence = self.replay.result()
        if (evidence["status"] != "passed" or evidence["check"] != "water96-array-v1"
                or type(paused_credits) is not int or paused_credits != evidence["paused_credits"]):
            raise ValueError("Water96 replay differs from the paused checkpoint")
        _verify_frame(self.image, self.measured)
        return {key: evidence[key] for key in ("credits", "total_droplets", "pauses", "resumes", "trace_sha256")}

    def recheck(self):
        """Never clear custody after loss or replacement of the replayed files."""
        if self.replay is None or not self.replay.done():
            raise ValueError("Missing Water96 replay before park")
        evidence = self.replay.result()
        _verify_frame(self.image, self.measured)
        files = {self.directory / k: v for k, v in evidence["sha256"].items()}
        files[self.trace] = evidence["trace_sha256"]
        if any(path.resolve() != path or digest(path) != expected for path, expected in files.items()):
            raise ValueError("Water96 evidence changed before park")


def _imager_status(machine, trigger_ns):
    """Keep adjacent raw packets. A gap between split reports is not a zero."""
    keys = ("monotonic_ns", "rx_to_main_thread_ms", "Current_command", "Last_retired", "cmd_depth",
            "Ext_counter", "Flashes", "Flash_delay", "Flash_droplets", "drop_total", "drop_remain",
            "Pressure_P", "Pressure_R", "Tar_print", "Tar_refuel", "print_active", "refuel_active")
    history = list(machine.status_history)
    # Capture both alternating halves before and after the final trigger and
    # at observation. A timeout can be many reports later than the trigger.
    pivot = next((i for i, row in enumerate(history) if row["monotonic_ns"] >= trigger_ns), len(history))
    return [{key: row[key] for key in keys if row.get(key) is not None}
            for i, row in enumerate(history) if pivot - 4 <= i < pivot + 6 or i >= len(history) - 4]


def imager_observation(machine, *, latest_only=False):
    """Best-effort cached observations, separate from command and recovery evidence."""
    try:
        reader = getattr(machine, "pickup_imager_diagnostic", None)
        if not reader:
            return {}
        attempts = reader().get("attempts")
        if not attempts:
            return {}
        if not isinstance(attempts, list) or not all(isinstance(r, dict) for r in attempts):
            raise ValueError("Invalid capture history")
        raw = json.dumps(attempts[-1:] if latest_only else attempts[-8:], allow_nan=False)
        if len(raw) > 12288:
            raise ValueError("Oversized capture history")
        result = dict(attempts=json.loads(raw))
    except Exception as exc:
        return dict(unavailable=type(exc).__name__)
    latest = result["attempts"][-1]
    # A write that raised might have reached the line. Anchor that case at
    # the start of the attempt without fabricating a trigger timestamp.
    anchor = latest.get("trigger_high_ns") or latest.get("started_ns")
    if latest_only or type(anchor) is not int:
        return result
    try:
        if hasattr(machine, "status_history"):
            reset = getattr(machine, "_last_reset_report", None) or {}
            status = dict(status=_imager_status(machine, anchor), transport_epoch=machine._transport_epoch,
                          last_reset_boot_count=reset.get("boot_count"))
            raw = json.dumps(status, allow_nan=False)
            if len(raw) > 12288:
                raise ValueError("Oversized status history")
            result.update(json.loads(raw))
    except Exception as exc:
        result["status_unavailable"] = type(exc).__name__
    return result


def app_observation(components, *, compact=False):
    """Best effort on the Qt thread. Only cached model data, never an I/O or camera worker wait."""
    now = time.time()
    try:
        from tools.virtual_workflows.array_status import snapshot
        row = snapshot(components)
        if compact:
            for name in ("text", "visible", "enabled", "rack_controls", "pause_button"):
                row.pop(name, None)
        row["observed_at_s"] = now
        machine = getattr(components, "machine", None)
        model = getattr(getattr(components, "model", None), "machine_model", None)
        camera = getattr(machine, "droplet_camera", None)
        # get_droplet_capture_state takes the worker's condition lock.
        row["camera_started"] = camera.camera is not None if hasattr(camera, "camera") else None
        row["capture_active"] = getattr(camera, "_cap_active", None)
        if row.get("connected") and model is not None:
            for key in ("current_command_num", "last_accepted_command_num", "gripper_open", "gripper_active",
                        "regulating_print_pressure", "regulating_refuel_pressure"):
                row[key] = getattr(model, key, None)
            row["print_pressure_psi"] = getattr(model, "current_print_pressure", None)
            row["refuel_pressure_psi"] = getattr(model, "current_refuel_pressure", None)
            command = machine.get_active_command_snapshot(row["current_command_num"])
            row["command_type"] = (command or {}).get("command_type")
            position = model.get_position_telemetry_snapshot()
            row["trust_epoch"] = position["trust_epoch"]
            axes = position["axes"]
            row["position_age_ms"] = {key: axis["age_ms"] for key, axis in axes.items()}
            row["reported_xyz"] = {key: axis["value"] if axis["age_ms"] is not None else None
                                   for key, axis in axes.items()}
        # No bad getter, NaN or oversized field can prevent the durable failure record.
        if compact and len(json.dumps(row, allow_nan=False)) > 4096:
            raise ValueError("Oversized observation")
        return row
    except Exception as exc:
        return dict(unavailable=type(exc).__name__, observed_at_s=now)


def performance_report(folder, session, *, roundtrip=None):
    """Summarize only this session's optional trace, after operational checks."""
    try:
        from tools.qualification.hil.telemetry_report import summarize

        path = folder / TELEMETRY
        partial = path.with_suffix(".partial")
        if partial.exists() or partial.is_symlink():
            if path.exists() or path.is_symlink():
                raise ValueError("Ambiguous telemetry files")
            path = partial
        if path.resolve(strict=True) != path or not path.is_file():
            raise ValueError("Unexpected telemetry path")
        summary = summarize(path, session=session, roundtrip=roundtrip)
        if len(json.dumps(summary, allow_nan=False)) > 64 * 1024:
            raise ValueError("Oversized telemetry summary")
        return summary
    except Exception as exc:
        return dict(coverage="unavailable", issues=[type(exc).__name__], session=session)


def watch_app_session(app, components, must_stop):
    from PySide6.QtCore import QTimer
    pickup = getattr(must_stop, "record_pickup", None)
    printing = getattr(must_stop, "printing", False)
    if pickup:
        scope = _scope(must_stop.calibration, printing)
        components.machine.restrict_to_pickup(must_stop.dispatch_guard(app), **scope)
    timer = QTimer(app)
    def check():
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
    if timer.isActive():
        from tools.qualification.hil.pass_capture import attach_capture
        from tools.qualification.hil.water96_design import install_water96

        # Only an admitted app owns this path. The diagnostic stream has no
        # authority over the command guard, the required trace or recovery.
        try:
            from tools.qualification.hil.diagnostic_snapshots import ARRAY_STAGES
            from tools.qualification.hil.telemetry_capture import attach_telemetry
            performance_path = must_stop.trace_path.with_name(TELEMETRY)
            if performance_path.exists() or performance_path.is_symlink():
                raise FileExistsError(TELEMETRY)
            telemetry = attach_telemetry(components.machine, performance_path.with_suffix(".partial"),
                                         must_stop.telemetry_session, image=getattr(must_stop, "telemetry_image", None),
                                         expired=must_stop, array_diagnostics=getattr(must_stop, "array_diagnostics", None))
        except Exception as exc:
            telemetry = None
            with suppress(OSError, ValueError):
                print(f"Water96 telemetry unavailable ({type(exc).__name__})", flush=True)

        setup = install_water96(components.view)
        last_step = None
        if not pickup or printing:
            trace = must_stop.trace_path
            capture = attach_capture(components.controller, trace.with_suffix(".partial"))
        if printing:
            array = _ArrayEvidence(must_stop, capture)
            must_stop.verify_array = array.verify_array
        if pickup:
            from tools.qualification.hil.water96_pickup import install_pickup
            interrupted = False

            def record(stage, **fields):
                nonlocal last_step, interrupted
                if printing and stage == "calibrated":
                    array.calibrated(fields)
                if printing and stage == "printed":
                    fields.update(array.receipt(fields["paused_credits"]))
                if printing and stage == "parked" and not interrupted:
                    array.recheck()
                if stage in ("failed", "cleanup_failed", "refused"):
                    fields["observed"] = app_observation(components, compact=True)
                if must_stop.calibration and last_step == "held" and stage in ("calibrated", "failed"):
                    imager = imager_observation(components.machine)
                    if imager:
                        fields["imager"] = imager
                if stage != "complete":
                    pickup(stage, components.machine.pickup_evidence(), **fields)
                if stage == "failed":
                    interrupted = True
                last_step = stage
                if telemetry is not None:
                    with suppress(Exception):
                        telemetry.record("stage", {"stage": stage})
                        if (not interrupted and stage in ARRAY_STAGES
                                and getattr(must_stop, "array_diagnostics", None) != "passive"):
                            telemetry.checkpoint(stage)

            install_pickup(app, components, setup, must_stop, record, **scope)

        # Sample only the admitted window. Observations are separate from evidence
        # of deposition, the authority timer and the lossless dispense trace.
        next_sample = 0.0
        last_stall_ns = time.monotonic_ns()

        def observe_performance(row):
            nonlocal last_stall_ns
            model = getattr(getattr(components, "model", None), "machine_model", None)
            sample = {key: row.get(key) for key in (
                "connected", "print_pressure_psi", "refuel_pressure_psi",
                "regulating_print_pressure", "regulating_refuel_pressure")}
            sample.update(pickup_step=last_step, epoch=getattr(components.machine, "_transport_epoch", None),
                          target_print_pressure_psi=getattr(model, "target_print_pressure", None),
                          target_refuel_pressure_psi=getattr(model, "target_refuel_pressure", None))
            telemetry.record("sample", sample)
            stall = getattr(app, "_labcraft_ui_heartbeat", {}).get("last_stall") or {}
            if stall.get("monotonic_ns", 0) > last_stall_ns:
                last_stall_ns = stall["monotonic_ns"]
                telemetry.record("stall", {"duration_ms": stall["duration_ms"]})

        def observe():
            nonlocal next_sample
            now = time.monotonic()
            if not timer.isActive() or now < next_sample:
                return
            next_sample = now + 1.0
            try:
                row = dict(app_observation(components), setup=setup.text())
                if telemetry is not None:
                    with suppress(Exception):
                        observe_performance(row)
                if pickup:
                    row.update(pickup_step=last_step, guard=components.machine.pickup_evidence())
                    if must_stop.calibration and last_step == "held":
                        sample = imager_observation(components.machine, latest_only=True)
                        if sample.get("attempts"):
                            row["last_imager_attempt"] = sample["attempts"][-1]
                # Retain the most recent refusal even if the operator leaves the
                # app open long enough for its original log line to age out.
                refusal = getattr(components.controller, "last_rack_refusal", None)
                if refusal:
                    row["last_rack_refusal"] = refusal[:512]
                line = json.dumps(row, allow_nan=False, separators=(",", ":"))
                if len("Water96 status " + line) > 4096 and "last_imager_attempt" in row:
                    del row["last_imager_attempt"]
                    line = json.dumps(row, allow_nan=False, separators=(",", ":"))
                if len("Water96 status " + line) > 4096:
                    row.pop("rack_controls", None)
                    row.pop("pause_button", None)
                    line = json.dumps(row, allow_nan=False, separators=(",", ":"))
                    if len("Water96 status " + line) > 4096:
                        raise ValueError("Oversized status")
            except Exception as exc:
                line = json.dumps(dict(unavailable=type(exc).__name__, observed_at_s=time.time()))
            try:
                print("Water96 status " + line, flush=True)
            except (OSError, ValueError):
                pass  # Logging cannot interrupt the timer or shutdown.

        timer.timeout.connect(observe)

        finished = False

        def finish_capture():
            nonlocal finished
            if finished:
                return
            finished = True
            timer.stop()
            if pickup:
                # Seal the final command counts only as this window exits. A
                # killed child or failed commit cannot supply a successful run.
                try:
                    if printing and array.replay is None:
                        capture.close()  # Retain the interrupted trace under its partial name.
                    guard = components.machine.pickup_evidence()
                    if last_step == "complete" and not must_stop() and not guard.get("failure"):
                        pickup("complete", guard)
                    elif interrupted and last_step not in ("failed", "cleanup_failed", "parked"):
                        pickup("cleanup_failed", guard, reason="App closed before verified recovery park",
                               observed=app_observation(components, compact=True))
                    elif not interrupted and last_step != "refused":
                        record("failed", reason=guard.get("failure") or "App closed before verified pickup completion")
                except Exception as exc:
                    print(f"Pickup evidence incomplete: {exc}", flush=True)
                return
            try:
                _publish(capture, trace)
            except (OSError, ValueError) as exc:
                print(f"Water96 trace could not be published ({exc})", file=sys.stderr, flush=True)

        app.aboutToQuit.connect(finish_capture)
        if telemetry is not None:
            telemetry_finished = False

            def finish_telemetry():
                nonlocal telemetry_finished
                if telemetry_finished:
                    return
                telemetry_finished = True
                try:
                    _publish(telemetry, performance_path)
                except Exception as exc:
                    with suppress(OSError, ValueError):
                        print(f"Water96 telemetry incomplete ({type(exc).__name__})", flush=True)
            app.aboutToQuit.connect(finish_telemetry)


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


def _verify_frame(image, measured):
    if (not image.is_file() or image.resolve() != image or image.stat().st_size == 0
            or digest(image) != measured["image_sha256"]):
        raise ValueError("Missing or changed imager calibration frame")


def calibrated_experiment(experiments, existing, measured, image, *, require_sweep=False):
    """Reopen the one new experiment before print or after the calibration-only run."""
    from tools.qualification.hil.water96_calibration import verify_saved
    candidates = [path for path in set(experiments.iterdir()) - existing
                  if (path / "execution_plan.json").is_file()]
    if len(candidates) != 1 or candidates[0].resolve() != candidates[0]:
        raise ValueError("Expected one new calibration experiment")
    _verify_frame(image, measured)
    options = {"require_sweep": True} if require_sweep else {}
    saved = verify_saved(candidates[0], measured["plan_id"], measured["head_id"], measured["volume_ul"], **options)
    fields = ("stock_id", "calibration_id", "measured_nl", "effective_nl", "drops_per_well", "plan_sha256")
    if saved != {key: measured[key] for key in fields}:
        raise ValueError("Saved calibration differs from the admitted measurement")
    return candidates[0].name


def launch(owner, request, config, state, folder):
    from DevelopmentHardwareAuthorization import create_authorization, ATTENDED_CONFIRMATION, CLEAR_ENVELOPE_CONFIRMATION
    from tools import firmware_state
    root = Path(config["development_machine_data_root"])
    repo = Path(request["development_repo"])
    action = request["action"]
    mode = request.get("array_diagnostics")
    _check_mode(action, mode)
    printing = action == "attended-array"
    calibration = printing or action == "attended-calibration"
    if (repo != CHECKOUT or config["development_store_id"] != PRINT_STORE or action not in contract.WATER96_ACTIONS
            or request["attended_confirmation"] != contract.ATTENDED_FIXTURES[action][1] or owner.closing()):
        raise ValueError("Unexpected operator app grant")
    trace = folder / WATER_TRACE
    image = folder / "droplet.png"
    if calibration and (image.exists() or image.is_symlink()):
        raise ValueError("Calibration requires a fresh image")
    if any(path.exists() or path.is_symlink() for path in (trace, trace.with_suffix(".partial"))):
        raise ValueError("Water96 requires a fresh session trace")
    settings = geometry(root)
    experiments = root / "development_runtime/experiments"
    existing = set(experiments.iterdir())
    compatibility = firmware_state.require_hardware_compatible(state, machine_id="LC-001",
        development_commit=request["expected_commit"], development_artifact_sha256=contract.PRINT_IMAGE,
        released_artifact_sha256=owner.release[1])
    auth = create_authorization(folder / "authorization.json", operator=request["operator"],
        expected_commit=request["expected_commit"], development_store_id=PRINT_STORE,
        development_machine_data_root=root, firmware_state_path=state.path,
        firmware_compatibility=dict(compatibility, released_artifact_sha256=owner.release[1]))
    command = ["/usr/bin/setpriv", "--no-new-privs", "--", request["shared_python"], "-B",
               str(repo / "tools/run_development_app.py"), "--enable-hardware", "--machine-data-root", str(root),
               "--operator", request["operator"], "--expected-commit", request["expected_commit"],
               "--hardware-authorization", str(auth), "--hardware-confirmation", ATTENDED_CONFIRMATION,
               "--clear-envelope-confirmation", CLEAR_ENVELOPE_CONFIRMATION]
    env = dict(os.environ, **desktop_environment(), PYTHONDONTWRITEBYTECODE="1")
    env[SESSION_ENV] = owner.id
    env[SCOPE_ENV] = action
    env.pop(DIAGNOSTICS_ENV, None)
    if mode is not None:
        env[DIAGNOSTICS_ENV] = mode
    env.pop("LABCRAFT_DFU_PERMIT", None)
    log_path = folder / "app.log"
    with log_path.open("xb") as log:
        child = subprocess.Popen(command, cwd=repo, env=env, stdin=subprocess.PIPE, stdout=log,
                                 stderr=subprocess.STDOUT, start_new_session=True)
        try:
            token = secrets.token_hex(32)
            register(owner.conn, owner.id, token, child.pid, auth, action, mode)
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
    if calibration or action == "attended-pickup":
        steps = pickup_steps(owner.conn, owner.id)
        for row in steps:
            if row["stage"] in ("refused", "failed", "cleanup_failed"):
                raise ValueError(f"Pickup stopped: {row['reason']} (last step: {steps[-1]['stage']})")
        contract.check_pickup(steps, **_scope(calibration, printing))
        hil._require_rack_clear(owner.conn)
        result = dict(status="passed", pid=child.pid, log_path=str(log_path), log_sha256=digest(log_path),
                      store_id=PRINT_STORE, fixture_sha256=settings, steps=steps)
        if not printing:
            if calibration:
                measured = next(row for row in steps if row["stage"] == "calibrated")
                result["experiment"] = calibrated_experiment(experiments, existing, measured, image)
            return result
    # Reopen the completed experiment only after the owned process group has exited.
    from tools.qualification.hil.water96_replay import replay_water96
    if not trace.is_file() or trace.with_suffix(".partial").exists():
        raise ValueError("Water96 trace did not close cleanly. Check the session app.log and water96.partial.")
    experiment = completed_experiment(experiments, existing)
    if printing:
        measured = next(row for row in steps if row["stage"] == "calibrated")
        _verify_frame(image, measured)
        evidence = replay_water96(trace, experiments / experiment["experiment"], measured=measured)
        result.update(experiment=experiment, water96=evidence, trace_path=str(trace))
        contract.check_array_receipt(result)
        return result
    evidence = replay_water96(trace, experiments / experiment["experiment"])
    if (evidence["status"] != "passed" or evidence["plan_id"] != experiment["plan_id"]
            or any(evidence["sha256"][name] != value for name, value in experiment["sha256"].items())):
        raise ValueError("Water96 evidence differs from the completed experiment")
    return dict(status="passed", experiment=experiment, water96=evidence, trace_path=str(trace),
                pid=child.pid, log_path=str(log_path), log_sha256=digest(log_path),
                store_id=PRINT_STORE, fixture_sha256=settings)
