from contextlib import closing, redirect_stdout
from datetime import datetime, timedelta, timezone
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

from test_attended_pressure import PressurePort
from test_hil_safe_pilot import bench, pilot, contract, control, firmware
from test_pressure_cadence_report import report as cadence_report
from test_qualification_runner import _raw_motion_envelope_selftest
from test_run_selftest_trace import _selftest_done
from test_timed_safe_pilot import campaign
from tools import attended_pressure as attended, service_motion
from tools.qualification.runner import run_qualification


@pytest.mark.parametrize("replies, expected", [
    ([b"Y\n"], "confirmed"), ([b"yes\n"], "confirmed"), ([b"n\n"], "denied"),
    ([b"NO\n"], "denied"), ([b"abort\n"], "denied"), ([b""], "denied"),
    ([b"\n", b"typo\n", b"y\n"], "confirmed"), ([b"expired"], None),
])
def test_operator_terminal_requires_fresh_yes_or_no(tmp_path, monkeypatch, capsys, replies, expected):
    session = str(uuid4())
    clock = [100.0]
    monkeypatch.setattr(service_motion.hil, "hil_control_root", lambda: tmp_path)
    monkeypatch.setattr(service_motion.hil, "hil_clock", lambda: clock[0])
    monkeypatch.setattr(service_motion.hil, "hil_boot_id", lambda: "test-boot")
    with closing(sqlite3.connect(tmp_path / "sessions.sqlite")) as db:
        db.execute("CREATE TABLE sessions(id TEXT, state TEXT, close_requested INTEGER, boot TEXT, expires REAL)")
        db.execute("INSERT INTO sessions VALUES(?, 'closing', 1, 'test-boot', 2000)", (session,))
        db.commit()
        service_motion.open_gate(db, session, 0, "recovery", 120)
        nonce, = db.execute("SELECT nonce FROM motion_2019_gates").fetchone()
        read_fd, write_fd = os.pipe()
        with os.fdopen(read_fd, "rb", buffering=0) as terminal, os.fdopen(write_fd, "wb", buffering=0) as keyboard:
            keyboard.write(b"Y\nY")  # Complete and partial input queued before the prompt.
            def flush(fd, queue):
                assert fd == read_fd and queue == 0
                assert os.read(fd, 4096) == b"Y\nY"

            monkeypatch.setitem(sys.modules, "termios", SimpleNamespace(tcflush=flush, TCIFLUSH=0))
            monkeypatch.setattr(terminal, "isatty", lambda: True)
            monkeypatch.setattr(service_motion.sys, "stdin", terminal)
            inputs = iter(replies)

            def readable(readers, *unused):
                assert readers == [read_fd]
                line = next(inputs)
                if line == b"expired":
                    clock[0] += 121
                    line = b"Y\n"
                if line:
                    keyboard.write(line)
                else:
                    keyboard.close()
                return readers, [], []

            monkeypatch.setattr(service_motion.select, "select", readable)
            service_motion.operator_console(session)
            assert list(inputs) == []
        assert db.execute("SELECT answer FROM motion_2019_gates").fetchone() == (expected,)
        output = capsys.readouterr().out
        assert "Type Y to confirm or N to decline" in output and nonce not in output
        if b"typo\n" in replies:
            assert output.count("Please enter Y or N.") == 2


class EnvelopePort(PressurePort):
    def __init__(self, rows, fault):
        super().__init__(rows, fault, None, attended.ServiceMotionSession)
        self.clearances = 0
        self.waits = 0

    def write(self, data):
        cmd, seq = data[2:4]
        if cmd != self.uart.CMD_RESUME:
            return super().write(data)
        number = int.from_bytes(self.uart.parse_tlvs(data[4:-2])[self.uart.TAG_SEQ32], "little")
        assert number == self.run
        if seq == 4:
            self.clearances += 1
            assert self.clearances == 1 and self.waits >= 1
            self.progress("service_z_confirmed")
            if self.fault != "loss-in-travel":
                for row in self.rows[4:]:
                    self.row(row)
                if self.fault != "missing-stop":
                    self.progress("service_motion_stopped")
                self.frames.append(_selftest_done(self.uart, self.run, 6, 6))
        else:
            assert seq == 0x7c
            self.resumes += 1
            if self.resumes == 1:
                for row in self.rows[2:4]:
                    self.row(row)
                if self.fault == "missing-prompt":
                    for row in self.rows[4:]:
                        self.row(row)
                    self.frames.append(_selftest_done(self.uart, self.run, 6, 6))
                else:
                    if self.fault == "wrong-run":
                        self.run ^= 1
                    self.progress("service_z_travel_clear")
                    if self.fault == "wrong-run":
                        self.run ^= 1
            elif not self.clearances:
                self.waits += 1
                if self.fault != "loss-at-gate":
                    self.progress("service_z_travel_clear")
        return len(data)


@pytest.mark.parametrize("fault", [None, "cancel-fixture", "deny-z", "late-z", "wrong-run",
                                   "missing-prompt", "missing-stop", "loss-at-gate", "loss-in-travel", "deny-recovery"])
def test_attended_2019_roundtrip(pilot, bench, cadence_report, monkeypatch, fault):
    session = str(uuid4())
    root = pilot.root / "control"
    rows = cadence_report["results"][:2]
    rows[0]["metrics"].update(build_epoch=contract.pilot_build_stamp(pilot.corrected), service_2019=1)
    rows[1]["metrics"]["boot"] = 1
    rows += [r for r in _raw_motion_envelope_selftest()["results"] if r["test_id"] != 2014]
    port = EnvelopePort(rows, fault)
    monkeypatch.setattr(attended.uart.serial, "Serial", lambda *args, **kw: port)
    monkeypatch.setattr(attended.hil, "hil_control_root", lambda: root)
    monkeypatch.setattr(attended.hil, "hil_boot_id", lambda: "test-boot")
    offset = [0]
    monkeypatch.setattr(attended.hil, "hil_clock", lambda: time.monotonic() + offset[0])
    monkeypatch.setattr(attended.os, "getppid", os.getpid)
    monkeypatch.setitem(sys.modules, "service_motion", service_motion)
    monkeypatch.setitem(sys.modules, "attended_pressure", attended)
    monkeypatch.setitem(pilot.worker, "watch_attendance", lambda *_: None)
    monkeypatch.setitem(pilot.worker, "LC001_UART", str(pilot.port))
    gates = []
    real_open = service_motion.open_gate

    def operator(db, key, run, stage, limit):
        real_open(db, key, run, stage, limit)
        gates.append(stage)
        if stage == "long-z" and fault == "loss-at-gate":
            return
        nonce, = db.execute("SELECT nonce FROM motion_2019_gates WHERE session=? AND stage=?", (key, stage)).fetchone()
        if fault == "late-z" and stage == "long-z":
            offset[0] += 61
            with pytest.raises(ValueError):
                service_motion.answer_gate(db, key, run, stage, nonce, True)
            return
        with pytest.raises(ValueError):
            service_motion.answer_gate(db, key, run + 1, stage, nonce, True)
        deny = (fault, stage) in {("cancel-fixture", "fixture"), ("deny-z", "long-z"), ("deny-recovery", "recovery")}
        service_motion.answer_gate(db, key, run, stage, nonce, not deny)
        with pytest.raises(ValueError):
            service_motion.answer_gate(db, key, run, stage, nonce, True)

    monkeypatch.setattr(service_motion, "open_gate", operator)
    real_run = pilot.worker["run"]

    def collector(cmd, **kw):
        if any(str(p).endswith("attended_pressure.py") for p in cmd):
            assert cmd[-1] == "motion-2019" and "LABCRAFT_DFU_PERMIT" not in kw["env"]
            monkeypatch.setenv("LABCRAFT_MOTION_PERMIT", kw["env"]["LABCRAFT_MOTION_PERMIT"])
            try:
                with redirect_stdout(io.StringIO()):
                    code = attended.collect(session, Path(cmd[-2]), attended.ServiceMotionSession)
            except OSError:
                code = 3
            return subprocess.CompletedProcess(cmd, code, "", "")
        if ("bash" in cmd and Path(cmd[cmd.index("--report") + 1]).parent.name == "released-restore"
                and not pilot.last_request.get("motion_recovery")):
            assert gates[-1] == "recovery" and fault != "deny-recovery"
        result = real_run(cmd, **kw)
        if "bash" in cmd:
            path = Path(cmd[cmd.index("--report") + 1])
            if path.parent.name == "candidate-1":
                raw = json.loads(path.read_bytes())
                next(r for r in raw["results"] if r["test_id"] == 1006)["metrics"]["service_2019"] = 1
                path.write_text(json.dumps(raw))
        return result

    monkeypatch.setitem(pilot.worker, "run", collector)
    expiry = (datetime.now(timezone.utc) + timedelta(minutes=40)).isoformat()
    code, original, report = pilot.attempt("--action", "attended-2019", "--candidate-commit", pilot.commit,
        "--attended-2019-id", session, "--attended-confirmation", contract.ATTENDED_2019,
        "--pilot-machine-uuid", pilot.uuid, "--execute", "--bench-mode", "--pilot-expires-utc", expiry)
    remote = report["remote_roundtrip"]
    assert (code == 0) == (fault is None), remote
    assert port.clearances == int(fault in (None, "loss-in-travel", "missing-stop", "deny-recovery"))
    assert port.starts == ([] if fault == "cancel-fixture" else ["SAFE", "FULL"])
    if fault == "deny-recovery":
        assert pilot.dispatched == [pilot.corrected] and "leave" not in bench[0]
        assert remote["final_firmware_role"] == "recovery-required"
    else:
        assert pilot.dispatched == [pilot.corrected, pilot.release] and bench[0][-1] == "leave"
        assert remote["final_evidence_verified"] and remote["stages"][-1]["safe_validation"]["result_count"] == 30
    if fault is None:
        assert gates == ["fixture", "long-z", "recovery"]
        raw = remote["attended_2019"]["motion_report"]
        assert service_motion.analyze(raw)["session"] == session
        raw["operator_interactions"].clear()
        with pytest.raises(ValueError):
            service_motion.analyze(raw)
    with pytest.raises(RuntimeError, match="already claimed"):
        pilot.dispatch(request=pilot.last_request)
    if fault == "deny-recovery":
        monkeypatch.setattr(firmware, "_git_text", lambda *unused: pilot.commit)
        def blob(repo, ref):
            name = ref.split(":", 1)[1]
            if name == pilot.artifact:
                return pilot.corrected
            return (firmware.REPO_ROOT / name).read_text(encoding="utf-8").encode("utf-8")
        monkeypatch.setattr(firmware, "_git_bytes", blob)
        args = ["--pi-host", "offline.invalid", "--action", "restore-released", "--bench-mode",
                "--recovery-of", str(original), "--released-tag", "v1.3.1", "--execute",
                "--pilot-expires-utc", expiry]
        assert firmware.main(args) == 1
        assert pilot.dispatched == [pilot.corrected]
        code, _, recovered = pilot.attempt("--action", "restore-released", "--bench-mode", "--recovery-of",
            str(original), "--pilot-expires-utc", expiry, "--attended-confirmation", contract.RECOVER_2019, "--execute")
        assert code == 0, recovered
        restored, = recovered["remote_roundtrip"]["stages"]
        assert restored["rom_identity"]["predecessor_sha256"] == remote["stages"][0]["artifact_sha256"]
        assert restored["safe_validation"]["result_count"] == 30
        assert pilot.dispatched == [pilot.corrected, pilot.release] and bench[0][-1] == "leave"
        assert control.hil_lookup(root, session)["state"] == "reconciled"


def test_generic_runner_refuses_live_production_manifest_and_unwitnessed_replay(tmp_path):
    with pytest.raises(ValueError, match="attended session"):
        run_qualification(manifest_ref="motion_envelope_service_v1")
    raw = _raw_motion_envelope_selftest()
    raw["results"] = [r for r in raw["results"] if r["test_id"] != 2014]
    raw["summary"] = dict(total=4, passed=4, failed=0)
    path = tmp_path / "raw.json"
    path.write_text(json.dumps(raw))
    result = run_qualification(manifest_ref="motion_envelope_service_v1", raw_report_path=path,
        machine_id="OFFLINE", identity_path=tmp_path / "id.json", output_root=tmp_path / "reports")
    assert result.returncode != 0
    assert any(c["name"] == "service_z_clearance" and not c["pass"] for c in result.report["host_checks"])


@pytest.mark.parametrize("damage", [None, "missing-stop", "stale-clearance", "wrong-session", "early-handoff"])
def test_timed_windows_command_replays_motion_evidence(campaign, cadence_report, damage):
    raw = cadence_report
    remote = campaign.pilot["remote_roundtrip"]
    candidate, release = remote["stages"][0], remote["stages"][-1]
    remote["stages"] = [candidate, release]
    stamp = candidate["live_build_stamp"]
    raw["results"] = raw["results"][:2] + [r for r in _raw_motion_envelope_selftest()["results"] if r["test_id"] != 2014]
    raw["results"][0]["metrics"].update(service_2019=1, version_len=len(stamp), build_epoch=stamp)
    raw["summary"] = dict(total=6, passed=6, failed=0)
    raw["host_checks"].append({"name": "service_motion_stopped", "pass": True, "details": {"run_id": raw["run_id"]}})
    key = campaign.args.run_id
    def gate(stage, run, start):
        return dict(session=key, stage=stage, run_id=run, opened=start, answered=start+1,
                    deadline=start+60, nonce=uuid4().hex[:16])
    raw["operator_interactions"] = [dict(gate("long-z", raw["run_id"], 120),
                                         prior_ids=[1006, 1041, 2012, 2013], mcu_confirmed=True)]
    checked = service_motion.analyze(raw)
    remote["motion_fixture"] = gate("fixture", 1, 100)
    remote["motion_handoff"] = gate("recovery", 0, 140)
    remote["attended_2019"] = dict(status="passed", flash_count=0, motion_report=raw, prior_run_id=1,
        motion_payload_sha256=service_motion.report_digest(raw),
        motion_validation=dict(checked, report_sha256="sha"), mcu_boot_count=checked["boot"], collector_evidence={"sha256":"sha"})
    if damage == "missing-stop":
        raw["host_checks"].pop()
    elif damage == "stale-clearance":
        raw["operator_interactions"][0]["answered"] += 100
    elif damage == "wrong-session":
        remote["motion_handoff"]["session"] = str(uuid4())
    elif damage == "early-handoff":
        remote["motion_handoff"] = gate("recovery", 0, 101)
    campaign.args.envelope_candidate = candidate["source_commit"]
    campaign.args.attended_confirmation = contract.ATTENDED_2019
    assert (campaign.run() == 0) == (damage is None)
    assert campaign.calls == ["initial-status", "sync", "validate", "lock-check", "attended-2019", "final-status"]
