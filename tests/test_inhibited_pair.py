"""HIL-8D.1. Execute the actual Windows/Pi owner source with no physical devices."""
from contextlib import closing, redirect_stdout
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import hashlib
import io
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import time
from types import SimpleNamespace
from uuid import uuid4

import pytest

import dfu_update
from test_hil_safe_pilot import bench, pilot, contract, firmware
from test_passive_startup import startup_check
from test_production_service import serial_fixture
from test_timed_safe_pilot import runner, host_status, bench_trial
from tests.fakes.pressure_log import diagnostic_log
from tools import hil_pilot_contract as local, pi_hil_session as hil
from tools.qualification import production_service as service
from tools.qualification.hil import inhibited as pair, inhibited_evidence as evidence


@pytest.fixture
def rig(pilot, bench, monkeypatch):
    key = str(uuid4())
    clock = [100.]
    digest = hashlib.sha256(pilot.corrected).hexdigest()
    stamp = contract.pilot_build_stamp(pilot.corrected)
    release = hashlib.sha256(pilot.release).hexdigest()
    baseline = firmware.file_sha256(pilot.state)
    root = pilot.root / "control"
    namespace = pilot.worker
    state = SimpleNamespace(fault=None, key=key, calls=[], workers=[], baseline=baseline,
                            events=[], pulses=[], starts=[], logs=[], boot=20, ids=[], root=root)
    for name, value in dict(HIL6E_V3_IMAGE=digest, HIL6E_V3_STAMP=stamp, INHIBITED_BUILD=(digest, stamp),
                            INHIBITED_RELEASE=release, LC001_MACHINE_UUID=pilot.uuid).items():
        monkeypatch.setattr(contract, name, value)
        monkeypatch.setattr(local, name, value)
        monkeypatch.setitem(namespace, name, value)
    monkeypatch.setattr(hil, "hil_clock", lambda: clock[0])
    monkeypatch.setitem(namespace, "hil_clock", hil.hil_clock)
    monkeypatch.setattr(pair, "time", SimpleNamespace(sleep=lambda delay: clock.__setitem__(0, clock[0]+delay+.001)))
    monkeypatch.setattr(os, "getppid", os.getpid)
    monkeypatch.setattr(service, "time", SimpleNamespace(monotonic=time.monotonic, sleep=lambda delay: None))
    monkeypatch.setattr(dfu_update, "_rom_devices", lambda: [])
    monkeypatch.setattr(dfu_update.BootReset, "__enter__", lambda pins: pins)
    monkeypatch.setattr(dfu_update.BootReset, "__exit__", lambda *args: None)
    monkeypatch.setattr(dfu_update.BootReset, "set_boot_enabled", lambda pins, enabled: state.events.append(enabled))

    def pulse(pins, low_ms):
        assert (pins.boot_chip, pins.rst_chip,
                pins.boot_offset, pins.rst_offset, pins.boot_active_high, pins.reset_active_low) == (
                    "gpiochip0", "gpiochip0", 24, 23, True, False)
        with closing(sqlite3.connect(root / "sessions.sqlite")) as db:
            assert db.execute("SELECT state FROM inhibited_work_v1 WHERE step='reset-only'").fetchone() == ("spent",)
        state.pulses.append(low_ms)
        if state.fault == "lost-pulse":
            raise OSError("lost reset reply")
        state.boot += {"unchanged": 0, "skipped": 2}.get(state.fault, 1)
    monkeypatch.setattr(dfu_update.BootReset, "pulse_reset", pulse)

    def contact(root, key, fd, phase, result, *, inhibited):
        assert inhibited
        with closing(sqlite3.connect(root / "sessions.sqlite")) as db, db:
            db.execute("UPDATE inhibited_contact_v1 SET contact=? WHERE session=?", (clock[0], key))
        if state.fault == "stale-clock":
            clock[0] += 3
        result.update(status="live", gaps=[])
        return result
    monkeypatch.setitem(namespace, "watch_attendance", contact)
    control = namespace["bench_control"]
    def custody(request, action):
        value = control(request, action)
        if action == "leave":
            value["result"]["released_state_sha256"] = firmware.file_sha256(pilot.state)
        return value
    monkeypatch.setitem(namespace, "bench_control", custody)

    class Reader:
        def __init__(self, command, *, cwd, stdin, stdout, stderr, start_new_session):
            assert start_new_session and "os.O_RDONLY" in command[-2] and "ssh" not in command
            compile(command[-2], "<reader>", "exec")
            self.returncode = None
            self.stdout = stdout
            self.stdin = io.BytesIO()
            self.pid = 41 + len(state.logs)
            state.logs.append(cwd.name)
            self.header = b"CP2102 /dev/ttyUSB0 55\nREADY\n"
            if len(state.logs) == 2 and state.fault == "reader-swap":
                self.header = self.header.replace(b"55", b"56")
            self.stdout.write(self.header)
            self.stdout.flush()
            state.ids = []
        def poll(self):
            return 1 if state.fault == "no-reader" else self.returncode
        def wait(self, timeout):
            if len(state.ids) == 6:
                text = diagnostic_log(state.ids, passive=True).replace("begin v=2", "begin v=3")
                if state.fault == "review":
                    text = text.replace("dispatch n=1 us=3,3,3", "dispatch n=1 us=3,3,13000")
                if state.fault == "truncate":
                    text = text[:-10]
                self.stdout.write(text.encode()[len(self.header):])
            self.returncode = 0
            return 0
    monkeypatch.setattr(pair, "subprocess", SimpleNamespace(Popen=Reader, PIPE=subprocess.PIPE,
                                                            TimeoutExpired=subprocess.TimeoutExpired))
    run = namespace["run"]
    def dispatch(command, **kw):
        token = kw.get("env", {}).get("LABCRAFT_INHIBITED_PERMIT")
        if token:
            if state.fault == "worker-cleanup":
                raise namespace["HilCleanupUnverified"]("child remains")
            assert kw["owned_group"] and command[-1] == key and "LABCRAFT_DFU_PERMIT" not in kw["env"]
            folder = kw["cwd"]
            state.workers.append(folder.name)
            ports = serial_fixture(monkeypatch, raw=2800 if state.fault == "pressure" else 1638,
                                   offset=10*len(state.workers))
            if state.fault == "lost-contact":
                clock[0] += 3
            with monkeypatch.context() as patch, redirect_stdout(io.StringIO()):
                patch.chdir(folder)
                code = pair.service_child(key, token)
                with pytest.raises(ValueError, match="spent"):
                    pair.service_child(key, token)
            state.calls.extend(len(x.writes) for x in ports)
            if not code:
                raw = json.loads((folder / "production-service.json").read_bytes())
                state.ids.extend(c["raw"]["run_id"] for c in raw["cases"])
            return subprocess.CompletedProcess(command, code, "", "")
        result = run(command, **kw)
        if "bash" in command or "-u" in command:
            filename = "--report" if "bash" in command else "--out"
            path = Path(command[command.index(filename) + 1])
            role = path.parent.name
            if role == "released-restore":
                if state.fault == "release-failure":
                    result.returncode = 1
                return result
            startup = role in ("candidate-1", "inhibited-restart")
            assert kw["env"].get("LABCRAFT_PASSIVE_STARTUP") == ("1" if startup else None)
            state.starts.append(role)
            raw = json.loads(path.read_bytes())
            run_id = raw["run_id"] = 100 + len(state.starts)
            state.ids.append(run_id)
            raw["host_checks"] = [c for c in raw["host_checks"] if c["name"] != "passive_startup_status"]
            for c in raw["host_checks"]:
                c["details"]["run_id"] = run_id
            cause = "pin" if state.pulses else "soft"
            if state.pulses and state.fault == "watchdog":
                cause = "iwdg"
            if role == "inhibited-item-1-witness":
                if state.fault == "reset-in-witness":
                    state.boot += 1
                if state.fault == "changed-target":
                    next(r for r in raw["results"] if r["test_id"] == 1006)["metrics"]["build_epoch"] = "other"
            if state.pulses and state.fault == "extra-soft-reset":
                state.boot += 1
                cause = "soft"
            row = next(r for r in raw["results"] if r["test_id"] == 1041)
            row["metrics"] = dict(boot=state.boot, reset=cause, fault="none", wdg_ct=0,
                                  pending=0, fault_ct=0, wdg_late="none")
            raw["startup_reset_report"] = None
            if startup:
                raw["startup_reset_report"] = dict(boot_count=state.boot, reset_seq32=run_id,
                    reset_cause=2 if state.pulses else 3, fault_count=0, watchdog_count=0, last_fault=0,
                    active_command=0, watchdog_late_task=0)
                if not state.pulses or state.fault != "missing-idle":
                    raw["host_checks"].append(startup_check(run_id))
            path.write_text(json.dumps(raw))
        return result
    monkeypatch.setitem(namespace, "run", dispatch)
    expiry = (datetime.now(timezone.utc) + timedelta(minutes=44)).isoformat()
    # Map filesystem calls, never rewrite the request. Both ends must hash identical bytes.
    def transport(*, request, **kw):
        pilot.last_request = deepcopy(request)
        paths = {request["production_repo"]: pilot.prod, request["development_repo"]: pilot.dev,
                 request["port"]: pilot.port, request["shared_python"]: Path(sys.executable),
                 request["workflow_config"]: pilot.config, request["remote_session_root"]: pilot.root / "pi-reports",
                 request["firmware_state_path"]: pilot.state}
        monkeypatch.setitem(namespace, "Path", lambda path: paths.get(path, Path(path)))
        with monkeypatch.context() as patch:
            patch.setattr(sys, "path", sys.path.copy())
            return namespace["firmware_session"](json.loads(json.dumps(request, sort_keys=True)))
    monkeypatch.setattr(firmware, "run_remote_roundtrip", transport)

    def execute():
        deadline = (datetime.now(timezone.utc) + timedelta(minutes=18)).isoformat() if state.fault == "no-budget" else expiry
        code, _, receipt = pilot.attempt("--action", "safe-pilot", "--bench-mode", "--execute",
            "--candidate-commit", pilot.commit, "--pilot-machine-uuid", pilot.uuid, "--pilot-expires-utc", deadline,
            "--operator", "offline operator", "--production-service-id", key, "--attended-confirmation", contract.INHIBITED_CONFIRMATION,
            "--inhibited-pair-state", baseline)
        state.wrapper = receipt
        assert "remote_roundtrip" in receipt, receipt.get("failure")
        remote = receipt["remote_roundtrip"]
        state.plan = pilot.last_request["inhibited_pair"]["plan"]
        return code, remote
    state.execute = execute
    return state


def test_one_install_one_application_reset_and_one_verified_release(rig, pilot, bench):
    code, remote = rig.execute()
    assert code == 0, (remote.get("failure"), remote.get("production_service", {}).get("error"))
    assert rig.workers == rig.logs == ["item-1", "item-2"]
    assert rig.starts == ["candidate-1", "inhibited-item-1-witness", "inhibited-restart", "inhibited-item-2-witness"]
    assert rig.pulses == [200] and rig.events == [False]
    assert len(rig.calls) == 8 and len(pilot.downloads) == 2
    assert remote["final_evidence_verified"] and bench[0][-1] == "leave"
    assert "attended_confirmation" not in json.loads((Path(remote["session_path"]) / "request.json").read_bytes())
    verified = evidence.replay(remote, rig.plan, rig.key, remote["operator"], firmware.file_sha256(pilot.state))
    assert [row["boot"] for row in verified] == [20, 21]
    assert "token" not in json.dumps(remote["production_service"])
    with pytest.raises(RuntimeError, match="already claimed"):
        pilot.worker["firmware_session"](pilot.last_request)


@pytest.mark.parametrize("fault,items,pulses", [
    ("no-reader", 0, 0), ("lost-contact", 1, 0), ("pressure", 1, 0), ("truncate", 1, 0),
    ("reader-swap", 1, 0), ("review", 1, 0), ("stop-after-spend", 1, 0),
    ("lost-pulse", 1, 1), ("unchanged", 1, 1), ("skipped", 1, 1), ("watchdog", 1, 1),
    ("missing-idle", 1, 1), ("stale-clock", 0, 0), ("extra-soft-reset", 1, 1),
    ("reset-in-witness", 1, 0), ("changed-target", 1, 0), ("no-budget", 0, 0),
    ("worker-cleanup", 0, 0), ("release-failure", 2, 1),
])
def test_interruptions_stop_before_next_slot(rig, pilot, bench, monkeypatch, fault, items, pulses):
    rig.fault = fault
    if fault == "stop-after-spend":
        spend = pair.spend_reset
        def cancel(owner, binding, token, check, reader):
            def stop():
                hil.hil_request_close(rig.root, rig.key)
                check()
            spend(owner, binding, token, stop, reader)
        monkeypatch.setattr(pair, "spend_reset", cancel)
    code, remote = rig.execute()
    assert code != 0 and remote["status"] == "failed"
    assert (len(rig.workers), len(rig.pulses)) == (items, pulses), remote.get("production_service", {}).get("error")
    result = remote["production_service"]
    if items < 2:
        assert result["items"][1]["status"] == "skipped"
    if fault == "review":
        assert result["items"][0]["status"] == "review"
    journal = hil.hil_lookup(rig.root, rig.key)
    if fault in ("stale-clock", "no-reader", "no-budget"):
        assert not pilot.downloads and not journal["requests"]
    elif fault in ("worker-cleanup", "release-failure"):
        assert not remote.get("final_evidence_verified") and journal["state"] == "recovery-required"
        assert "leave" not in bench[0]
    else:
        assert remote["final_evidence_verified"] and journal["state"] == "closed"
        assert [r["id"] for r in journal["requests"]] == ["candidate-1", "close"]
        assert pilot.dispatched == [pilot.corrected, pilot.release]
    if fault in ("stop-after-spend", "lost-pulse"):
        with closing(sqlite3.connect(rig.root / "sessions.sqlite")) as db:
            assert db.execute("SELECT state FROM inhibited_work_v1 WHERE step='reset-only'").fetchone() == ("spent",)


def test_pair_scope_is_not_a_simulation_or_standalone_grant(rig, pilot):
    assert rig.execute()[0] == 0
    grant = pilot.worker["session_grant"]
    original = pilot.last_request
    assert grant(original)["max_attempts"] == 1
    for extra in ({"attended_confirmation": contract.PRODUCTION_SERVICE_CONFIRMATION},
                  {"attended_confirmation": ""}, {"inhibited_pair": {}}, {"bench_mode": False},
                  {"production_service_id": None}, {"app_mcu_id": rig.key}, {"pressure_trains": 2},
                  {"action": "attended-startup"}, {"action": "roundtrip"}, {"reset": "simulation"},
                  {"released_artifact_sha256": "0"*64}, {"machine_uuid": str(uuid4())}):
        with pytest.raises(ValueError):
            grant(dict(original, **extra))
    for name, value in (("reset", {"count": 2}), ("items", []), ("reserve_s", 599),
                        ("profile", "passive-v1"), ("pairs", 200), ("recorder", 2)):
        changed = deepcopy(original)
        changed["inhibited_pair"]["plan"][name] = value
        with pytest.raises(ValueError):
            grant(changed)
    standalone = dict(original)
    del standalone["inhibited_pair"]
    with pytest.raises(ValueError):
        grant(standalone)


def test_replay_rejects_mixed_or_incomplete_evidence(rig, pilot):
    _, remote = rig.execute()
    for fault in ("grant", "reset", "swap", "release", "service", "idle", "observer", "drain", "controller"):
        changed = deepcopy(remote)
        report = changed["production_service"]
        a, b = report["items"]
        if fault == "grant":
            report["parent"]["state"] = "changed"
        elif fault == "reset":
            report["reset"]["entry"]["boot"] += 1
        elif fault == "swap":
            report["items"].reverse()
        elif fault == "release":
            changed["final_evidence_verified"] = False
        elif fault == "service":
            b["service"] = a["service"]
        elif fault == "idle":
            b["entry"] = a["entry"]
        elif fault == "observer":
            b["observer"]["log"] = a["observer"]["log"]
        elif fault == "drain":
            a["drain_s"] = 0
        else:
            changed["stages"][1]["rom_identity"]["usb_path"] = "other"
        with pytest.raises(ValueError):
            evidence.replay(changed, rig.plan, rig.key, remote["operator"], firmware.file_sha256(pilot.state))


def test_preview_and_no_approved_build(monkeypatch, tmp_path, capsys):
    assert contract.INHIBITED_BUILD is None
    head = firmware._git_text(firmware.REPO_ROOT, "rev-parse", "HEAD")
    args = ["--pi-host", "offline.invalid", "--run-id", str(uuid4()), "--output-root", str(tmp_path),
            "--inhibited-pair-candidate", head]
    monkeypatch.setattr(runner, "execute", lambda *a, **kw: pytest.fail("must never dispatch"))
    assert runner.main([*args, "--dry-run"]) == 0
    plan = json.loads(capsys.readouterr().out)
    assert plan["admitted"] is False and plan["reset"]["count"] == 1 and plan["pairs"] == 0
    assert len(plan["items"]) == 2
    expiry = (datetime.now(timezone.utc) + timedelta(minutes=44)).isoformat()
    assert runner.main([*args, "--execute", "--operator", "test", "--expires-utc", expiry,
                        "--attended-confirmation", contract.INHIBITED_CONFIRMATION]) == 1
    assert "No approved" in capsys.readouterr().err
    assert not list(tmp_path.iterdir())


def test_timed_runner_uses_only_owner_observers_and_requires_final_status(rig, pilot, tmp_path, monkeypatch):
    code, remote = rig.execute()
    assert code == 0
    wrapper = rig.wrapper
    assert wrapper["inhibited_grant_sha256"] == remote["production_service"]["parent"]["grant"]
    monkeypatch.setattr(runner.wired, "RELEASE", local.INHIBITED_RELEASE)
    monkeypatch.setattr(runner, "CONFIG_SHA", runner.workflow.canonical_sha256({}))
    monkeypatch.setattr(runner.performance, "capture", lambda *a: pytest.fail("duplicate reader"))
    args = SimpleNamespace(run_id=rig.key, pi_host="offline.invalid", operator=remote["operator"],
        ssh_identity_file=None, expires_utc=(datetime.now(timezone.utc) + timedelta(minutes=44)).isoformat(),
        inhibited_pair_candidate=pilot.commit, inhibited_plan=rig.plan, candidate_image=pilot.last_request["development_artifact_sha256"],
        attended_confirmation=contract.INHIBITED_CONFIRMATION)
    calls = []
    def run(script, params):
        folder = Path(params["OutputRoot"])
        calls.append(folder.name)
        child = folder / "trial"
        child.mkdir(parents=True)
        out = ""
        if folder.name.endswith("status"):
            current = rig.baseline if folder.name == "initial-status" else firmware.file_sha256(pilot.state)
            (child / "status.json").write_text(json.dumps(host_status("today", current)))
        if folder.name == "lock-check":
            trial = bench_trial()
            trial["exit"]["result"]["released_state_sha256"] = rig.baseline
            out = json.dumps(trial)
        if folder.name == "safe-pilot":
            assert params["InhibitedPairState"] == rig.baseline and params["ProductionServiceId"] == rig.key
            (child / "roundtrip.json").write_text(json.dumps(wrapper))
            out = "Firmware wrapper elapsed_ms=120000"
        return subprocess.CompletedProcess([], 0, out, "")
    assert runner.execute(args, tmp_path / "timed", started=time.monotonic(), started_utc="now", run=run) == 0
    assert calls == list(runner.STEPS)


@pytest.mark.parametrize("age", [None, 2.99, 3.0, 4.0])
def test_actual_heartbeat_updates_owner_journal_without_revival(tmp_path, age):
    worker = {"__name__": "inhibited_heartbeat_test"}
    exec(firmware.REMOTE_FIRMWARE_ROUNDTRIP, worker)
    key = str(uuid4())
    worker.update(hil_clock=lambda: 100., select=SimpleNamespace(select=lambda *_: ([1], [], [])),
                  os=SimpleNamespace(read=lambda *_: b"."),
                  threading=SimpleNamespace(Thread=lambda **kw: SimpleNamespace(start=lambda: None)))
    with closing(sqlite3.connect(tmp_path / "sessions.sqlite")) as db:
        with db:
            db.execute("CREATE TABLE inhibited_contact_v1(session TEXT PRIMARY KEY, contact REAL)")
            db.execute("INSERT INTO inhibited_contact_v1 VALUES(?,?)", (key, None if age is None else 100-age))
        if age is None or age < 3:
            worker["watch_attendance"](tmp_path, key, 1, inhibited=True)
            assert db.execute("SELECT contact FROM inhibited_contact_v1").fetchone() == (100.,)
        else:
            with pytest.raises(RuntimeError, match="expired Pi heartbeat"):
                worker["watch_attendance"](tmp_path, key, 1, inhibited=True)
            assert db.execute("SELECT contact FROM inhibited_contact_v1").fetchone() == (100-age,)


def test_spent_reset_cannot_run_again_or_be_used_as_service(rig, pilot, monkeypatch):
    original = pair.spend_reset
    def attempt(owner, binding, token, check, reader):
        with pytest.raises(ValueError, match="spent"):
            pair.ServicePermit(owner.conn, owner.id, token)
        original(owner, binding, token, check, reader)
        with pytest.raises(ValueError, match="consumed"):
            original(owner, binding, token, check, reader)
    monkeypatch.setattr(pair, "spend_reset", attempt)
    assert rig.execute()[0] == 0
    assert rig.pulses == [200] and len(pilot.downloads) == 2


def test_no_live_admission_in_lower_wrapper(monkeypatch, capsys):
    monkeypatch.setattr(firmware, "run_remote_roundtrip", lambda **kw: pytest.fail("unexpected SSH"))
    assert firmware.main(["--action", "safe-pilot", "--bench-mode", "--execute",
        "--pi-host", "offline.invalid", "--candidate-commit", "b"*40, "--released-tag", "v1.3.1",
        "--pilot-machine-uuid", contract.LC001_MACHINE_UUID, "--production-service-id", str(uuid4()),
        "--attended-confirmation", contract.INHIBITED_CONFIRMATION, "--inhibited-pair-state", "a"*64]) == 1
    assert "no approved firmware" in capsys.readouterr().err


def test_operator_must_be_explicit_even_if_system_account_exists(rig, pilot, capsys):
    assert firmware.main(["--action", "safe-pilot", "--bench-mode", "--execute",
        "--pi-host", "offline.invalid", "--candidate-commit", pilot.commit, "--released-tag", "v1.3.1",
        "--pilot-machine-uuid", pilot.uuid, "--production-service-id", rig.key,
        "--attended-confirmation", contract.INHIBITED_CONFIRMATION, "--inhibited-pair-state", rig.baseline]) == 1
    assert "fresh operator" in capsys.readouterr().err
    assert not pilot.downloads
