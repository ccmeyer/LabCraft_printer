"""Single-use admission and external evidence for the locked LC-001 UART suite."""

from contextlib import closing
import json
import os
from pathlib import Path
import secrets
import sqlite3
import subprocess
import sys

from tools import pi_hil_session as hil
from tools.qualification import app_mcu_report as report


def issue(owner, binding):
    token = secrets.token_hex(32)
    with owner.conn:
        owner.conn.execute("""CREATE TABLE IF NOT EXISTS app_mcu_runs(
            session TEXT PRIMARY KEY, token TEXT NOT NULL, pid INTEGER NOT NULL,
            binding TEXT NOT NULL, claimed INTEGER NOT NULL DEFAULT 0)""")
        owner.conn.execute("INSERT INTO app_mcu_runs(session,token,pid,binding) VALUES(?,?,?,?)",
                           (owner.id, hil.hil_digest(token), os.getpid(), json.dumps(binding)))
    return token


class Permit:
    def __init__(self, db, session, token):
        self.db, self.session = db, session
        with db:
            row = db.execute("""UPDATE app_mcu_runs SET claimed=1
                WHERE session=? AND token=? AND pid=? AND claimed=0 RETURNING binding""",
                             (session, hil.hil_digest(token), os.getppid())).fetchone()
            if not row:
                raise ValueError("Missing or spent app-to-MCU grant")
            self.check()
        self.binding = json.loads(row[0])

    def check(self):
        row = self.db.execute("""SELECT s.state,s.close_requested,s.boot,s.expires,a.pid
            FROM sessions s JOIN app_mcu_runs a ON a.session=s.id WHERE s.id=?""", (self.session,)).fetchone()
        if (not row or row[0] != "open" or row[1] or row[2] != hil.hil_boot_id()
                or hil.hil_clock() >= row[3] - 600 or row[4] != os.getppid()):
            raise ValueError("App-to-MCU session expired, closed or lost its owner")

    def write(self, operation):
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            self.check()
            operation()


def collect(permit, session, folder):
    from tools import hil_pilot_contract as contract
    from . import regulator_recovery_report as recovery
    from . import app_pressure_report as pressure
    bound = permit.binding
    app_pressure = bound.get("suite") == pressure.SUITE
    if app_pressure:
        from .hil import attended
        if "plan" in bound:
            from .hil import app_qualification, inhibited
            if not isinstance(permit, inhibited.ServicePermit):
                raise ValueError("The monitored app requires its own permit")
            trial = app_qualification.check_binding(bound, session)
        else:
            contract.app_pressure_preview(bound["action"], bound["image"])
            trial = attended.select(bound["action"])
        trial.require_binding(bound)
        if bound["machine_uuid"] != contract.LC001_MACHINE_UUID or not bound.get("safe_run"):
            raise ValueError("Missing pressure fixture or SAFE witness")
    regulators = bound.get("suite") == recovery.SUITE
    if regulators and (bound["image"] != contract.M45_RECOVERY_IMAGE or
                       bound["machine_uuid"] != contract.LC001_MACHINE_UUID or not bound.get("safe_run")):
        raise ValueError("Wrong regulator recovery image, machine or SAFE witness")
    if not app_pressure and not regulators and bound.get("suite", report.SUITE) != report.SUITE:
        raise ValueError("Permit belongs to a different suite")
    from tools import firmware_state
    from AppVersion import get_app_version
    from ApplicationComposition import ApplicationRoots, DEVELOPMENT_HARDWARE_RUNTIME_CONTEXT
    from MachineData import resolve_machine_data_base
    from MachineDataBootstrap import BootstrapState, MachineDataBootstrap
    from MachineDataDevelopment import load_development_store
    from Controller import Controller
    from Model import Model
    from PySide6.QtWidgets import QApplication
    import serial
    from .app_mcu_suite import ObservedMachine, PORT, Trace, UART_PROFILE, run_cases

    stream = (folder / "events.jsonl").open("x", encoding="utf-8")
    trace = Trace(stream)
    analyzer = pressure if app_pressure else recovery if regulators else report
    repo = Path(__file__).resolve().parents[2]
    evidence = {"suite": analyzer.SUITE, "session": session, "binding": bound,
                "status": "failed", "events": trace.events}
    try:
        permit.check()
        if (repo != Path(bound["checkout"]) or folder.resolve() != Path(bound["folder"])
                or subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=repo, text=True).strip() != bound["commit"]
                or subprocess.check_output(["git", "branch", "--show-current"], cwd=repo).strip()
                or subprocess.check_output(["git", "status", "--porcelain"], cwd=repo).strip()):
            raise ValueError("Suite checkout or evidence binding changed")
        store = load_development_store(bound["data_root"])
        state = firmware_state.load_state(Path(bound["state_path"]))
        if (store.store_id != bound["store_id"] or state.sha256 != bound["state_sha256"]
                or state.role != "development" or state.payload["flash_transaction_id"] != session):
            raise ValueError("Development store or installed firmware evidence changed")
        firmware_state.require_hardware_compatible(state, machine_id=bound["machine_id"],
            development_commit=bound["commit"], development_artifact_sha256=bound["image"],
            released_artifact_sha256=bound["release"])
        app = QApplication.instance() or QApplication([])
        base = resolve_machine_data_base(explicit_root=store.root, app_local_data_root=folder, repo_root=repo)
        bootstrap = MachineDataBootstrap(base, app_version=get_app_version(repo), app_commit=bound["commit"],
                                         deployment_gate_enabled=False)
        if bootstrap.inspect().state is not BootstrapState.READY:
            raise ValueError("The bound development store is not ready")
        with closing(bootstrap.open_ready()) as context:
            if str(context.paths.machine_uuid) != bound["machine_uuid"]:
                raise ValueError("Active development machine changed before suite bootstrap")
            roots = ApplicationRoots.development(context)
            model = Model(profile=UART_PROFILE, config_root=roots.config_root,
                          experiments_root=roots.experiments_root, calibration_memory_root=roots.calibration_memory_root,
                          droplet_imager_optics_path=roots.droplet_imager_optics_path, canonical_existing_only=True)
            class SuiteSerial(serial.Serial):
                def write(self, frame):
                    count = super().write(frame)
                    if count != len(frame):
                        raise OSError("Incomplete app UART write")
                    return count

            def serial_factory(port, baud, **kwargs):
                permit.check()
                if port != PORT or baud != 115200 or kwargs.get("exclusive") is not True:
                    raise ValueError("Suite requires the exclusive LC-001 command UART")
                return SuiteSerial(port, baud, **dict(kwargs, write_timeout=0.25))
            if regulators:
                from .regulator_recovery import RecoveryMachine, run_recovery
            machine_type = RecoveryMachine if regulators else ObservedMachine
            if app_pressure:
                from functools import partial
                if bound["action"] == contract.APP_CASES["d12"]:
                    from .app_pressure import DryMachine, run_dry as run_pressure
                    machine_type = DryMachine
                elif bound["action"] == contract.APP_CASES["d03"]:
                    from .app_pressure import VacuumMachine, run_vacuum as run_pressure
                    machine_type = VacuumMachine
                else:
                    from .app_pressure import PressureMachine, run_pressure
                    machine_type = partial(PressureMachine, action=bound["action"])
            machine = machine_type(model, trace, permit.write, serial_factory=serial_factory, black_box_log_dir=folder)
            controller = Controller(machine, model, profile=UART_PROFILE, runtime_context=DEVELOPMENT_HARDWARE_RUNTIME_CONTEXT,
                                    machine_data_paths=context.paths, authorized_machine_context=context)
            if app_pressure:
                run_pressure(machine, controller, trace, permit)
                evidence["host_checks"] = trial.confirm(trace.events)
            else:
                if regulators:
                    run_recovery(machine, controller, trace, permit)
                else:
                    run_cases(machine, controller, trace, permit.check)
                evidence["host_checks"] = analyzer.analyze(trace.events)
            if not all(row["pass"] for row in evidence["host_checks"]):
                raise ValueError("App transport assertions failed")
            evidence["status"] = "passed"
    except Exception as exc:
        evidence["error"] = str(exc)
    finally:
        stream.close()
        if not regulators and not app_pressure:
            evidence.setdefault("host_checks", report.analyze(trace.events))
        filename = "attended-regulators.json" if regulators else "app-mcu.json"
        if app_pressure:
            filename = bound["action"] + ".json"
        with (folder / filename).open("xb") as stream:
            stream.write(report.evidence_bytes(evidence))
    return 0 if evidence["status"] == "passed" else 2


def main():
    session = sys.argv[1]
    uri = (hil.hil_control_root() / "sessions.sqlite").as_uri() + "?mode=rw"
    with closing(sqlite3.connect(uri, uri=True, timeout=0.25)) as db:
        permit = Permit(db, session, os.environ.pop("LABCRAFT_APP_MCU_PERMIT"))
        folder = Path(permit.binding["folder"])
        sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "FreeRTOS-interface"))
        return collect(permit, session, folder)


if __name__ == "__main__":
    sys.exit(main())
