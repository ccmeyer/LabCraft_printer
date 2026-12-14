from contextlib import closing, redirect_stdout
from datetime import datetime, timedelta, timezone
import io
import hashlib
from copy import deepcopy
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

from test_attended_pressure import PressurePort, add_six_markers
from test_hil_safe_pilot import bench, pilot, contract, control, firmware
from test_pressure_cadence_report import report as cadence_report
from test_qualification_runner import _raw_motion_envelope_selftest
from test_run_selftest_trace import _selftest_done
from test_timed_safe_pilot import campaign
from tools import attended_pressure as attended, service_motion
from tools.qualification.runner import run_qualification


@pytest.mark.parametrize("replies, expected", [
    ([b"Y\n"], "confirmed"), ([b"yes\n"], "confirmed"), ([b"n\n"], "denied"),
    ([b"NO\n"], "denied"), ([b"abort\n"], "denied"), ([b""], None),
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


@pytest.mark.parametrize("delay, expected", [(2, "confirmed"), (121, None)])
def test_reopened_terminal_uses_original_prompt_and_deadline(tmp_path, monkeypatch, delay, expected):
    session = str(uuid4())
    now = [100.]
    monkeypatch.setattr(service_motion.hil, "hil_control_root", lambda: tmp_path)
    monkeypatch.setattr(service_motion.hil, "hil_boot_id", lambda: "boot")
    monkeypatch.setattr(service_motion.hil, "hil_clock", lambda: now[0])
    monkeypatch.setitem(sys.modules, "termios", SimpleNamespace(tcflush=lambda *_: None, TCIFLUSH=0))
    monkeypatch.setattr(service_motion.select, "select", lambda readers, *_: (readers, [], []))
    with closing(sqlite3.connect(tmp_path / "sessions.sqlite")) as db:
        db.execute("CREATE TABLE sessions(id TEXT, state TEXT, close_requested INTEGER, boot TEXT, expires REAL)")
        db.execute("INSERT INTO sessions VALUES(?, 'closing', 1, 'boot', 2000)", (session,))
        db.commit()
        service_motion.open_gate(db, session, 0, "recovery", 120)
        original = db.execute("SELECT nonce,opened,deadline FROM motion_2019_gates").fetchone()
        for reply in (b"", b"Y\n"):
            read_fd, write_fd = os.pipe()
            with os.fdopen(write_fd, "wb") as keyboard:
                keyboard.write(reply)
            with os.fdopen(read_fd, "rb") as terminal:
                monkeypatch.setattr(terminal, "isatty", lambda: True)
                monkeypatch.setattr(service_motion.sys, "stdin", terminal)
                if reply:
                    now[0] += delay
                    # Exit the console after its first scan of any expired prompt.
                    monkeypatch.setattr(service_motion.time, "sleep", lambda _: now.__setitem__(0, 3000))
                service_motion.operator_console(session)
            if not reply:
                assert service_motion.gate_status(db, session, "recovery") == "pending"
        assert db.execute("SELECT nonce,opened,deadline,answer FROM motion_2019_gates").fetchone() == (*original, expected)


def test_unclaimed_motion_grant_is_never_replayed(pilot, bench, monkeypatch):
    session = str(uuid4())
    expiry = (datetime.now(timezone.utc) + timedelta(minutes=40)).isoformat()
    calls = []
    def unreachable_at_launch(*, request, **kwargs):
        calls.append(request["action"])
        if len(calls) == 1:
            raise firmware.FirmwareTransportError("lost SSH before acknowledgement")
        assert request == {"action": "session-status", "windows_transaction_id": session}
        return {"session_id": session, "state": "unknown"}
    monkeypatch.setattr(firmware, "run_remote_roundtrip", unreachable_at_launch)
    monkeypatch.setattr(firmware, "time", SimpleNamespace(monotonic=time.monotonic, monotonic_ns=time.monotonic_ns,
                                                         sleep=lambda _: None))
    monkeypatch.setattr(contract, "SIX_DRIVER_IMAGE", hashlib.sha256(pilot.corrected).hexdigest())
    code, _, report = pilot.attempt("--action", "attended-2019", "--candidate-commit", pilot.commit,
        "--attended-2019-id", session, "--attended-confirmation", contract.SIX_MOTION,
        "--pilot-machine-uuid", pilot.uuid, "--execute", "--bench-mode", "--pilot-expires-utc", expiry)
    assert code == 1 and report["status"] == "awaiting-pi-result"
    assert calls == ["attended-2019", "session-status", "session-status", "session-status"]
    assert not pilot.dispatched and "remote_roundtrip" not in report


@pytest.mark.parametrize("action", ["attended-2019", "attended-2104"])
def test_lost_transport_during_motion_rejoins_detached_owner(tmp_path, monkeypatch, action):
    session = str(uuid4())
    request = dict(action=action, windows_transaction_id=session, pilot_candidates=[dict(commit="A", sha256="a")])
    if action == "attended-2104":
        request.update(bench_mode=True, attended_2104_id=session, attended_confirmation=contract.SIX_PRESSURE,
                       development_artifact_sha256=contract.SIX_DRIVER_IMAGE)
    grant_sha = control.hil_digest(contract.candidate_grant(request, 1))
    connection = dict(pi_host="offline.invalid", pi_user="fixture", identity_file=None)
    # Use the real SSH bootstrap and journal. Replace the remote endpoint with a
    # local subprocess and the device operations with recorded, bounded steps.
    source, entry = firmware.REMOTE_FIRMWARE_ROUNDTRIP.rsplit('if __name__ == "__main__":', 1)
    root_override = f"\nhil_control_root = lambda: Path({str(tmp_path)!r})\n"
    source += root_override + '''
def firmware_session(request):
    key = request["windows_transaction_id"]
    root = hil_control_root()
    with PiHilSession.open(root, key, candidate_grant(request, 1), boot="test", clock=time.monotonic,
                           duration=60, reserve=10, recovery_binding={"release":"R"}) as owner:
        def record(step):
            with (root / "steps").open("a") as log:
                print(step, file=log)
        owner.execute("candidate-1", "candidate", ["A","a"], lambda: record("flash"), timeout_s=1)
        record("FULL start")
        (root / "in-move").touch()
        stop = time.monotonic() + 20
        while not (root / "finish-move").exists() and time.monotonic() < stop:
            time.sleep(.02)
        assert (root / "finish-move").exists()
        record("move completed")
        owner.execute("close", "restore", "R", lambda: record("restore"), timeout_s=1)
        owner.finish(dict(action=request["action"], transaction_id=key, windows_transaction_id=key, status="passed",
                          final_evidence_verified=True, final_firmware_role="released", bench_exit={"result":{"restored":True}}),
                     verified=True)
'''
    monkeypatch.setattr(firmware, "REMOTE_FIRMWARE_ROUNDTRIP", source + 'if __name__ == "__main__":' + entry)
    monkeypatch.setattr(firmware, "SESSION_SUPPORT", firmware.SESSION_SUPPORT + root_override)
    original_run = subprocess.run
    lookups = []

    def local_ssh(command, *, input, timeout, **options):
        assert command[0] == "ssh" and command[-3:-1] == ["python3", "-"]
        local = [sys.executable, "-B", "-", command[-1]]
        if command[-1] == session:
            lookups.append(session)
            status = original_run(local, input=input, timeout=timeout, **options)
            if json.loads(status.stdout)["state"] == "open":
                (tmp_path / "finish-move").touch()
            return status
        assert not (tmp_path / "in-move").exists(), "Disconnected Windows resent the grant"
        with subprocess.Popen(local, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as transport:
            with transport.stdin:
                transport.stdin.write(input.encode())
            end = time.monotonic() + 15
            while not (tmp_path / "in-move").exists() and transport.poll() is None and time.monotonic() < end:
                time.sleep(.02)
            if not (tmp_path / "in-move").exists():
                transport.kill()
                pytest.fail(transport.stderr.read().decode())
            transport.kill()
        return subprocess.CompletedProcess(command, 255, "", "connection lost during simulated move")

    monkeypatch.setattr(subprocess, "run", local_ssh)
    with pytest.raises(firmware.FirmwareTransportError):
        firmware.run_remote_roundtrip(request=request, **connection)
    assert (tmp_path / "steps").read_text().splitlines() == ["flash", "FULL start"]
    result = firmware.reconnect_motion_observer(session, grant_sha, time.monotonic() + 20, connection, action)
    assert len(lookups) >= 2 and result["final_firmware_role"] == "released"
    assert (tmp_path / "steps").read_text().splitlines() == ["flash", "FULL start", "move completed", "restore"]
    receipt = control.hil_lookup(tmp_path, session)
    assert not receipt["close_requested"] and firmware.motion_receipt(receipt, session, grant_sha, action) == result
    if action == "attended-2104":
        with pytest.raises(firmware.FirmwareWorkflowError, match="no matching motion report"):
            firmware.motion_receipt(receipt, session, grant_sha, "attended-2019")
    with pytest.raises(firmware.FirmwareWorkflowError, match="different motion grant"):
        firmware.motion_receipt(receipt, session, "different")
    with pytest.raises(firmware.FirmwareWorkflowError, match="identity differs"):
        firmware.motion_receipt(receipt, str(uuid4()), grant_sha)


def timing_rows(slow):
    def row(test, name, **metrics):
        return {"test_id": test, "name": name, "pass": True, "metrics": metrics}
    def home(seq, legs, x, y):
        return row(2097, "xy_timing_home", seq=seq, legs=legs, xs=250, ys=500 if 4 <= seq <= 7 else 250,
                   xr=x+16, xc=x+2, xf=x, xg=10*seq, yr=y+16, yc=y, yf=y, yg=10*seq+1)
    yield home(1, 0, -4, 2)
    yield home(2, 0, 0, 2)
    yield home(3, 0, -2, -2)
    pairs = [(43750, 0), (0, 33500), (43750, 33500)]
    for leg, (dx, dy) in enumerate([pair for pair in pairs for _ in range(2)] * 2, 1):
        n = max(dx, dy)
        yield row(2087, "xy_step_move", leg=leg, x=dx, y=dy, hz=40000, acc=140000,
                  arr=2249, cpu=180000000, tim=90000000, irq=n, peak=3800, end=6000, late=12)
        for p, count in enumerate((10000, n-20000, 10000)):
            intervals = count - (p == 0)
            irqs = count - (p == 2)
            slow_phase = slow and p == 1
            ticks = 2250 if p == 1 else 4400
            dt = 2 * ticks + (2250 if slow_phase else 0)
            yield row(2088, "xy_step_phase", leg=leg, p=p, n=intervals, ticks=intervals*ticks,
                      cy=intervals*dt, lo=dt, hi=dt, irq=irqs, sum=irqs*3200, max=3800,
                      r=irqs if slow_phase else 0, first=10001 if slow_phase else 0,
                      last=n-10000 if slow_phase else 0, cmin=1125 if slow_phase else 900,
                      cmax=1190 if slow_phase else 1124)
        yield row(2089, "xy_step_timer", leg=leg, r=n-20000 if slow else 0, pending=0,
                  rp=0, delay=500 if slow else 0, miss=0, slack=100, guard=1125, decisions=n-1)
        if leg in (2, 4, 6):
            yield home(3 + leg//2, leg, -4-leg, 2+leg)
    yield home(7, 12, 20, -2)
    yield home(8, 12, -4, 2)
    yield row(2097, "xy_timing_capture", legs=12, xd=24, yd=4)


def test_timing_home_attribution_repeat_and_independent_drift_gate():
    rows = [dict(test_id=i) for i in (1006, 1041)] + list(timing_rows(False))
    def measure():
        return service_motion.timing_measurements(rows)
    data = measure()
    assert data["within_limit"] and data["baseline_span"] == {"x": 4, "y": 4}
    assert len(data["legs"]) == 12
    assert [h["stage"] for h in data["homes"]] == [
        "reference", "baseline_2", "baseline_3", "after_x", "after_y",
        "after_xy", "after_combined", "immediate_repeat"]
    assert [h["x"]["stopped_delta"] for h in data["homes"]] == [0, 4, 2, -2, -4, -6, 24, 0]
    x = data["homes"][6]["x"]
    assert (x["raw_delta"], x["confirmed_delta"], x["debounce_travel"], x["stop_travel"]) == (24, 24, 14, 2)
    for drift in (25, 26, 28):
        rows[-3]["metrics"].update(xr=12+drift, xc=drift-2, xf=drift-4)
        rows[-1]["metrics"]["xd"] = drift
        assert measure()["within_limit"] == (drift == 25)
    rows[-1]["metrics"]["xd"] = 24
    with pytest.raises(ValueError, match="combined drift"):
        measure()


@pytest.mark.parametrize("index,change", [
    (2, {"xr": -3.0}), (3, {"xg": 10}), (3, {"yc": 0}), (4, {"yr": -10}),
    (2, {"xs": 100}), (3, {"ys": 100}), (5, {"x": 43900}), (15, {"xs": 100}),
    (15, {"seq": 5}), (15, {"legs": 4}), (15, {"ys": 250}), (-2, {"xf": False}),
])
def test_timing_home_rejects_stale_reordered_and_invalid_samples(index, change):
    rows = [dict(test_id=i) for i in (1006, 1041)] + list(timing_rows(False))
    rows[index]["metrics"].update(change)
    with pytest.raises(ValueError):
        service_motion.timing_measurements(rows)


def repeat_rows():
    for seq in range(11):
        start = 250 if seq else 0
        x, y = (seq - 2, 2 * seq - 3) if seq else (4300, 3400)
        yield dict(test_id=2097, name="xy_timing_home", **{"pass": True},
                   metrics=dict(seq=seq, legs=0, xs=start, xr=x+16, xc=x+2, xf=x, xg=10*seq+1,
                                ys=start, yr=y+16, yc=y, yf=y, yg=10*seq+2))
    yield dict(test_id=2097, name="xy_timing_capture", **{"pass": True}, metrics=dict(legs=0, xd=9, yd=18))


def home_traces(seq):
    for axis in ("x", "y"):
        yield dict(kind="progress", stage="gantry_home", axis=axis, ok=1, done=1, phase="backoff",
                   why="ok", ms=1800, sw0=0, sw1=0, cand=2, conf=2, rej=0, sat=0, seen=1, raw=1, fs=1, leg_ms=180)
        yield dict(kind="progress", stage="gantry_move", axis=axis, pos0=250 if seq else 0, pos1=250,
                   coarse=256, cs=1, cr=1, cmd=250, toward=0, start=0, term=1, fail=0, to=0, arr=65535,
                   **{"from": 0})


def add_home_traces(raw):
    for seq in range(11):
        for metrics in home_traces(seq):
            raw["host_checks"].append({"name": "xy_home_trace", "pass": True,
                "details": dict(run_id=raw["run_id"], seq=seq, metrics=metrics)})


def test_repeat_home_span_excludes_settling_and_includes_every_measured_home():
    raw = dict(results=[dict(test_id=i) for i in (1006, 1041)] + list(repeat_rows()),
               run_id=17, host_checks=[])
    add_home_traces(raw)
    for span in (25, 26):
        raw["results"][-2]["metrics"].update(xr=span+1, xc=span, xf=span-1)
        raw["results"][-1]["metrics"]["xd"] = span
        score = service_motion.repeat_measurements(raw)
        assert score["span"] == dict(x=span, y=18)
        assert score["within_limit"] is (span == 25)
    for index, edit in [(2, dict(legs=2)), (3, dict(seq=2)), (4, dict(ys=0)),
                        (3, dict(xg=1)), (4, dict(yg=12)), (5, dict(xc=32)),
                        (-1, dict(yd=17)), (-1, dict(legs=12))]:
        damaged = deepcopy(raw)
        damaged["results"][index]["metrics"].update(edit)
        with pytest.raises(ValueError):
            service_motion.repeat_measurements(damaged)
    for index, edit in [(0, dict(sw0=1)), (1, dict(pos1=249)), (2, dict(fs=0)),
                        (4, dict(axis="y")), (13, dict(term=3)), (-2, dict(sw1=1))]:
        damaged = deepcopy(raw)
        damaged["host_checks"][index]["details"]["metrics"].update(edit)
        with pytest.raises(ValueError):
            service_motion.repeat_measurements(damaged)
    for edit in [dict(seq=0), dict(run_id=2)]:
        damaged = deepcopy(raw)
        damaged["host_checks"][-1]["details"].update(edit)
        with pytest.raises(ValueError):
            service_motion.repeat_measurements(damaged)


class TimingPort(PressurePort):
    clearances = 0

    def progress(self, stage):
        if stage == self.scope.ready_stage and self.fault != "timing-missing":
            super().progress("sg_ready_24_20_16")
        super().progress(stage)

    def write(self, data):
        if data[2] != self.uart.CMD_RESUME:
            return super().write(data)
        assert data[3] == 0x7c
        self.resumes += 1
        if self.resumes == 1:
            self.progress("timing_z_home")
        elif self.resumes == 2:
            if self.fault in ("timing-trip", "home-trip"):
                self.progress("sg_fault_1")
            elif self.fault != "timing-loss":
                for row in self.rows[2:]:
                    if self.scope is attended.RepeatHomeSession and row["name"] == "xy_timing_home":
                        seq = row["metrics"]["seq"]
                        for m in home_traces(seq):
                            if seq == 3 and m["axis"] == "y" and m["stage"] == "gantry_home":
                                if self.fault == "home-release":
                                    m["sw1"] = 1
                                if self.fault == "home-missing":
                                    continue
                            self.row(dict(test_id=0, name="selftest_progress", metrics=m, **{"pass": True}))
                    self.row(row)
                drift = self.fault == "timing-drift"
                if not drift:
                    self.progress("sg_clear_end")
                if self.fault != "timing-stop":
                    self.progress("service_motion_stopped")
                    if self.fault != "timing-no-idle":
                        self.progress("uart6_idle")
                self.frames.append(_selftest_done(self.uart, self.run, len(self.rows),
                                                  len(self.rows)-int(drift), int(drift), drift))
        return len(data)


class EnvelopePort(PressurePort):
    def __init__(self, rows, fault):
        super().__init__(rows, fault, None, attended.SixMotionSession)
        self.clearances = 0
        self.waits = 0

    def progress(self, stage):
        if stage == "service_motion_ready":
            super().progress("sg_ready_24_20_16")
        super().progress(stage)

    def row(self, row):
        super().row(row)
        test = row["test_id"]
        if test in (2012, 2013, 2015, 2016):
            if test == 2013 and self.fault == "sg-missing":
                return
            if test == 2012 and self.fault == "sg-trip":
                self.progress("sg_fault_8")
                return
            self.progress(f"sg_clear_{test}")
            if test == 2016:
                self.progress("sg_clear_end")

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
                    self.progress("uart6_idle")
                self.frames.append(_selftest_done(self.uart, self.run, 6, 6))
        else:
            assert seq == 0x7c
            self.resumes += 1
            if self.resumes == 1:
                if self.fault == "six-home":
                    # Replay the early 2019 stop with synthetic per-axis evidence.
                    for axis in ("x", "y"):
                        failed = axis == "y"
                        home = dict(stage="gantry_home", ok=int(not failed), done=1,
                                    phase="fine" if failed else "backoff",
                                    why="fine_unconfirmed" if failed else "ok", sw1=int(failed))
                        move = dict(stage="gantry_move", pos1=-702 if failed else 250,
                                    cmd=8000 if failed else 250, term=1, to=0)
                        for fields in (home, move):
                            super().row(dict(test_id=0, name="selftest_progress",
                                             metrics=dict(kind="progress", axis=axis, **fields), **{"pass": True}))
                    for row in self.rows[2:]:
                        super().row(dict(row, metrics=dict(phase="xy_reverse_reference_home", home_to=1),
                                         **{"pass": False}))
                    self.progress("service_motion_stopped")
                    self.frames.append(_selftest_done(self.uart, self.run, 6, 2, 4, True))
                    return len(data)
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


@pytest.mark.parametrize("fault", ["home-normal", "home-missing", "home-release", "home-trip", "home-deny-recovery",
                                   "home-probe", "timing-normal", "timing-slow", "timing-missing", "timing-trip", "timing-loss", "timing-stop",
                                   "timing-deny-recovery", "timing-drift", "timing-no-idle", "timing-no-uart",
                                   None, "six-home", "cross-write", "sg-trip", "sg-missing", "observer-loss", "torn-reply", "revoke", "cancel-fixture", "deny-z", "late-z", "wrong-run",
                                   "missing-prompt", "missing-stop", "loss-at-gate", "loss-in-travel", "deny-recovery"])
def test_attended_2019_roundtrip(pilot, bench, cadence_report, monkeypatch, fault):
    session = str(uuid4())
    root = pilot.root / "control"
    rows = cadence_report["results"][:2]
    rows[0]["metrics"].update(build_epoch=contract.pilot_build_stamp(pilot.corrected), service_2019=1)
    rows[1]["metrics"]["boot"] = 1
    home_only = str(fault).startswith("home-")
    timing = home_only or str(fault).startswith("timing-")
    if timing:
        rows[0]["metrics"].update(service_2019=0, sg_timing=1, sg_xyz=1)
        rows += list(repeat_rows() if home_only else timing_rows(fault == "timing-slow"))
        if fault == "timing-drift":
            rows[-3]["metrics"].update(xr=40, xc=26, xf=24)
            rows[-1]["metrics"]["xd"] = 28
            rows[-1]["pass"] = False
        scope = attended.RepeatHomeSession if home_only else attended.TimingSession
        port = TimingPort(rows, fault, None, attended.TimingSession if fault == "home-probe" else scope)
    else:
        rows += [r for r in _raw_motion_envelope_selftest()["results"] if r["test_id"] != 2014]
        port = EnvelopePort(rows, fault)
    rows[0]["metrics"].update(uart6=1, attended_2104=int(not timing), sg_xyz=1)
    digest = hashlib.sha256(pilot.corrected).hexdigest()
    key = "HOME_IMAGE" if home_only else "TIMING_IMAGE" if timing else "SIX_DRIVER_IMAGE"
    monkeypatch.setattr(contract, key, digest)
    monkeypatch.setitem(pilot.worker, key, digest)
    if fault == "revoke":
        port.stop = lambda _: control.hil_request_close(root, session)
        original_progress = port.progress
        def revoke_during_xy(stage):
            original_progress(stage)
            if stage == "service_z_travel_clear":
                port.pending_stop = "close"
        port.progress = revoke_during_xy
    monkeypatch.setattr(attended.uart.serial, "Serial", lambda *args, **kw: port)
    monkeypatch.setattr(attended.hil, "hil_control_root", lambda: root)
    monkeypatch.setattr(attended.hil, "hil_boot_id", lambda: "test-boot")
    offset = [0]
    monkeypatch.setattr(attended.hil, "hil_clock", lambda: time.monotonic() + offset[0])
    monkeypatch.setattr(attended.os, "getppid", os.getpid)
    monkeypatch.setitem(sys.modules, "service_motion", service_motion)
    monkeypatch.setitem(sys.modules, "attended_pressure", attended)
    monkeypatch.setitem(pilot.worker, "watch_attendance", lambda *_: pytest.fail("2019 used a Windows heartbeat"))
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
        deny = (fault, stage) in {("cancel-fixture", "fixture"), ("deny-z", "long-z"),
                                  ("deny-recovery", "recovery"), ("timing-deny-recovery", "recovery"),
                                  ("home-deny-recovery", "recovery")}
        service_motion.answer_gate(db, key, run, stage, nonce, not deny)
        with pytest.raises(ValueError):
            service_motion.answer_gate(db, key, run, stage, nonce, True)

    monkeypatch.setattr(service_motion, "open_gate", operator)
    real_run = pilot.worker["run"]

    def collector(cmd, **kw):
        if any(str(p).endswith("attended_pressure.py") for p in cmd):
            assert cmd[-1] == action
            assert "LABCRAFT_DFU_PERMIT" not in kw["env"]
            monkeypatch.setenv("LABCRAFT_MOTION_PERMIT", kw["env"]["LABCRAFT_MOTION_PERMIT"])
            try:
                with redirect_stdout(io.StringIO()):
                    code = attended.collect(session, Path(cmd[-2]), attended.SCOPES[cmd[-1]])
            except OSError:
                code = 3
            return subprocess.CompletedProcess(cmd, code, "", "")
        if ("bash" in cmd and Path(cmd[cmd.index("--report") + 1]).parent.name == "released-restore"
                and not pilot.last_request.get("motion_recovery")):
            if fault == "timing-no-uart":
                assert not gates and not port.starts
            else:
                assert gates[-1] == "recovery" and fault not in ("deny-recovery", "timing-deny-recovery", "home-deny-recovery")
        result = real_run(cmd, **kw)
        if "bash" in cmd:
            path = Path(cmd[cmd.index("--report") + 1])
            if path.parent.name == "candidate-1":
                raw = json.loads(path.read_bytes())
                build = next(r for r in raw["results"] if r["test_id"] == 1006)["metrics"]
                build["service_2019"] = int(not timing)
                build.update(uart6=1, attended_2104=int(not timing), sg_xyz=1)
                if timing:
                    build["sg_timing"] = 1
                if fault == "timing-no-uart":
                    del build["uart6"]
                path.write_text(json.dumps(raw))
        return result

    monkeypatch.setitem(pilot.worker, "run", collector)
    lost_reply = fault in ("observer-loss", "torn-reply")
    if lost_reply:
        calls = []
        def drop_reply(*, request, **kwargs):
            calls.append(request["action"])
            if request["action"] == "session-status":
                assert request == {"action": "session-status", "windows_transaction_id": session}
                receipt = control.hil_lookup(root, session)
                # The offline endpoint maps the real Pi paths into tmp_path.
                assert receipt["request_digest"] == control.hil_digest(pilot.worker["session_grant"](pilot.last_request))
                return dict(receipt, request_digest=expected_grant[0])
            assert calls == ["attended-2019"]
            expected_grant.append(control.hil_digest(contract.candidate_grant(request, 1)))
            pilot.dispatch(request=request)
            if fault == "torn-reply":
                raise firmware.FirmwareWorkflowError("Pi returned malformed firmware evidence.")
            raise firmware.FirmwareTransportError("lost final SSH reply")
        expected_grant = []
        monkeypatch.setattr(firmware, "run_remote_roundtrip", drop_reply)
    expiry = (datetime.now(timezone.utc) + timedelta(minutes=40)).isoformat()
    action = "attended-xy-home" if home_only else "attended-2097" if timing else "attended-2019"
    code, original, report = pilot.attempt("--action", action, "--candidate-commit", pilot.commit,
        f"--{action}-id", session, "--attended-confirmation", contract.SIX_GRANTS[action],
        "--pilot-machine-uuid", pilot.uuid, "--execute", "--bench-mode", "--pilot-expires-utc", expiry)
    remote = report["remote_roundtrip"]
    assert "windows_attendance" not in report and "attendance" not in remote
    assert (code == 0) == (fault in (None, "timing-normal", "timing-slow", "home-normal") or lost_reply), remote
    assert port.clearances == int(lost_reply or fault in (None, "loss-in-travel", "missing-stop", "deny-recovery"))
    if fault is None:
        assert remote["attended_2019"]["six_driver_uart"]["transfers"] == 156
    if fault in (None, "six-home"):
        raw = remote["attended_2019"]["motion_report"]
        watch = next(c["details"] for c in raw["host_checks"] if c["name"] == "selftest_progress_watchdog")
        if fault == "six-home":
            assert gates == ["fixture", "recovery"] and port.resumes == 1
            # The simulated ABORT reply replaces the queued DONE counters.
            # Verify the actual failed rows received before that reply.
            assert raw["aborted"] and port.aborts == 1
            assert [r["test_id"] for r in raw["results"] if not r["pass"]] == [2012, 2013, 2015, 2016]
            x, xm, y, ym = watch["gantry_home"]
            assert x["axis"] == xm["axis"] == "x" and x["ok"] == 1 and xm["pos1"] == 250
            assert y["axis"] == ym["axis"] == "y" and y["why"] == "fine_unconfirmed" and y["sw1"] == 1
            assert ym["cmd"] == 8000 and ym["pos1"] == -702 and ym["to"] == 0
            with pytest.raises(ValueError):
                service_motion.analyze(raw)
        else:
            assert "gantry_home" not in watch
    if fault in ("sg-trip", "sg-missing", "cross-write"):
        assert gates == ["fixture", "recovery"] and port.aborts == 1
    assert port.starts == ([] if fault in ("cancel-fixture", "timing-no-uart") else ["SAFE"] if fault == "home-probe" else ["SAFE", "FULL"])
    if fault in ("deny-recovery", "timing-deny-recovery", "home-deny-recovery"):
        assert pilot.dispatched == [pilot.corrected] and "leave" not in bench[0]
        assert remote["final_firmware_role"] == "recovery-required"
    else:
        assert pilot.dispatched == [pilot.corrected, pilot.release] and bench[0][-1] == "leave"
        assert remote["final_evidence_verified"] and remote["stages"][-1]["safe_validation"]["result_count"] == 30
    if timing:
        if fault == "timing-no-uart":
            assert not gates and not port.starts
            return
        assert gates == ["fixture", "recovery"]
        if fault in ("timing-missing", "timing-trip", "home-trip"):
            assert port.aborts == 1
        if fault == "timing-drift":
            pull = remote["attended_2097"]
            assert pull["status"] == "failed" and "motion_validation" not in pull
            raw = pull["motion_report"]
            evidence = service_motion.timing_measurements(raw["results"])
            assert not evidence["within_limit"] and evidence["home"]["xd"] == 28
            assert evidence["homes"][-1]["x"]["stopped_delta"] == 0
            with pytest.raises(ValueError):
                service_motion.analyze_timing(raw)
        if code == 0 and home_only:
            probe = remote["attended_xy_home"]
            raw = probe["motion_report"]
            check = service_motion.analyze_timing(raw, home_only=True)
            assert check["span"] == {"x": 9, "y": 18}
            assert check["settling"]["x"]["stopped"] == 4300 and len(check["homes"]) == 10
            assert probe["six_driver_uart"] == attended.verify_six_report(raw, True, timing=True, home_only=True)
            with pytest.raises(ValueError):
                service_motion.analyze_timing(raw)
        elif code == 0:
            raw = remote["attended_2097"]["motion_report"]
            check = service_motion.analyze_timing(raw)
            assert remote["attended_2097"]["six_driver_uart"] == attended.verify_six_report(raw, True, timing=True)
            assert check["timing_alert"] == (fault == "timing-slow")
            for leg in check["legs"]:
                cruise = leg["phases"]["cruise"]
                assert cruise["measured_us"] == (37.5 if fault == "timing-slow" else 25)
                assert cruise["irq_mean_us"] == pytest.approx(3200/180)
            assert check["within_limit"] and check["homes"][6]["x"]["stopped_delta"] == 24
            for index, change in [(0, dict(sg_timing=0)), (5, dict(x=0)), (7, dict(ticks=1)),
                                  (7, dict(irq=0)), (9, dict(r=99)), (-1, dict(xd=26)),
                                  (15, dict(yf=-26)), (-2, dict(xf=-32)), (3, dict(xf=-28))]:
                edited = json.loads(json.dumps(raw))
                edited["results"][index]["metrics"].update(change)
                with pytest.raises(ValueError):
                    service_motion.analyze_timing(edited)
    if lost_reply:
        assert calls == ["attended-2019", "session-status"] and report["observer_reply_error"]
        before = original.read_bytes()
        with pytest.raises(SystemExit) as refused:
            firmware.main(["--pi-host", "offline.invalid", "--status-of", str(original), "--close-of", str(original)])
        assert refused.value.code == 2
        assert calls == ["attended-2019", "session-status"]
        assert firmware.main(["--pi-host", "offline.invalid", "--status-of", str(original)]) == 0
        collected = json.loads(original.with_name("observed-roundtrip.json").read_bytes())
        assert collected["status"] == "retrieved" and collected["remote_roundtrip"] == remote
        assert before == original.read_bytes() and calls[-1] == "session-status"
    if fault is None or lost_reply:
        assert gates == ["fixture", "long-z", "recovery"]
        raw = remote["attended_2019"]["motion_report"]
        assert service_motion.analyze(raw)["session"] == session
        if fault is None:
            checked = service_motion.analyze(raw, stallguard=True)
            assert checked["stallguard"] == dict(sgthrs=dict(xr=24, xl=24, y=20, z=16),
                                                 cleared=[2012, 2013, 2015, 2016], trips=0, uart_idle=True)
            for damage in ("missing", "duplicate", "different-run", "wrong-window", "fault", "threshold"):
                edited = deepcopy(raw)
                checks = edited["host_checks"]
                events = [r for r in checks if r["name"] == "gantry_stallguard"]
                if damage == "missing":
                    checks.remove(events[-1])
                elif damage == "duplicate":
                    checks.append(events[2])
                elif damage == "different-run":
                    events[2]["details"]["run_id"] ^= 1
                elif damage == "wrong-window":
                    events[3]["details"]["prior_ids"].pop()
                elif damage == "fault":
                    events[3]["details"]["stage"] = "sg_fault_1"
                else:
                    events[0]["details"]["stage"] = "sg_ready_255_20_16"
                with pytest.raises(ValueError):
                    service_motion.analyze(edited, stallguard=True)
            with pytest.raises(ValueError):
                service_motion.analyze(raw, stallguard=False)
        raw["operator_interactions"].clear()
        with pytest.raises(ValueError):
            service_motion.analyze(raw)
    with pytest.raises(RuntimeError, match="already claimed"):
        pilot.dispatch(request=pilot.last_request)
    if fault in ("deny-recovery", "timing-deny-recovery", "home-deny-recovery"):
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


@pytest.mark.parametrize("mode", ["2019", "2097", "home"])
@pytest.mark.parametrize("damage", [None, "sg-six-stale", "sg-wrong-grant", "sg-lost-end", "missing-stop",
                                    "bad-interaction", "wrong-session", "early-handoff", "missing-idle"])
def test_timed_windows_command_replays_motion_evidence(campaign, cadence_report, mode, damage):
    timing, home_only = mode != "2019", mode == "home"
    raw = cadence_report
    remote = campaign.pilot["remote_roundtrip"]
    candidate, release = remote["stages"][0], remote["stages"][-1]
    remote["stages"] = [candidate, release]
    stamp = candidate["live_build_stamp"]
    legs = list(repeat_rows() if home_only else timing_rows(False)) if timing else [
        r for r in _raw_motion_envelope_selftest()["results"] if r["test_id"] != 2014]
    raw["results"] = raw["results"][:2] + legs
    build = raw["results"][0]["metrics"]
    build.update(service_2019=int(not timing), attended_2104=int(not timing), sg_xyz=1, uart6=1,
                 version_len=len(stamp), build_epoch=stamp)
    if timing:
        build["sg_timing"] = 1
    raw["summary"] = dict(total=len(legs)+2, passed=len(legs)+2, failed=0)
    raw["host_checks"].append({"name": "service_motion_stopped", "pass": True, "details": {"run_id": raw["run_id"]}})
    key = campaign.args.run_id
    def gate(stage, run, start):
        return dict(session=key, stage=stage, run_id=run, opened=start, answered=start+1,
                    deadline=start+60, nonce=uuid4().hex[:16])
    clearance = dict(gate("long-z", raw["run_id"], 120), prior_ids=[1006, 1041, 2012, 2013], mcu_confirmed=True)
    raw["operator_interactions"] = [] if timing else [clearance]
    if home_only:
        add_home_traces(raw)
    stages = service_motion.HOME_STAGES if home_only else service_motion.TIMING_STAGES if timing else service_motion.GUARD_STAGES
    raw["host_checks"][-1:-1] = [
        {"name": "gantry_stallguard", "pass": True,
         "details": dict(stage=name, prior_ids=prior, run_id=raw["run_id"])}
        for name, prior in stages]
    candidate["artifact_sha256"] = contract.HOME_IMAGE if home_only else contract.TIMING_IMAGE if timing else contract.SIX_DRIVER_IMAGE
    add_six_markers(raw, stages[-1][1])
    checked = service_motion.analyze_timing(raw, home_only=home_only) if timing else service_motion.analyze(raw)
    remote["motion_fixture"] = gate("fixture", 1, 100)
    remote["motion_handoff"] = gate("recovery", 0, 140)
    action = "attended-xy-home" if home_only else "attended-2097" if timing else "attended-2019"
    checkout = attended.verify_six_report(raw, True, timing=timing, home_only=home_only)
    remote[action.replace("-", "_")] = dict(status="passed", flash_count=0, motion_report=raw, prior_run_id=1,
        six_driver_uart=checkout,
        motion_payload_sha256=service_motion.report_digest(raw),
        motion_validation=dict(checked, report_sha256="sha"), mcu_boot_count=checked["boot"], collector_evidence={"sha256":"sha"})
    if damage == "missing-stop":
        raw["host_checks"].remove(next(c for c in raw["host_checks"] if c["name"] == "service_motion_stopped"))
    elif damage == "sg-lost-end":
        raw["host_checks"].remove(next(c for c in raw["host_checks"] if c["name"] == "gantry_stallguard" and c["details"]["stage"] == "sg_clear_end"))
    elif damage == "bad-interaction":
        clearance["answered"] += 100
        raw["operator_interactions"] = [clearance]
    elif damage == "missing-idle":
        raw["host_checks"].pop()
    elif damage == "wrong-session":
        remote["motion_handoff"]["session"] = str(uuid4())
    elif damage == "early-handoff":
        remote["motion_handoff"] = gate("recovery", 0, 101)
    if home_only:
        campaign.args.home_candidate = candidate["source_commit"]
    elif timing:
        campaign.args.timing_candidate = candidate["source_commit"]
    else:
        campaign.args.envelope_candidate = candidate["source_commit"]
    campaign.args.attended_confirmation = contract.SIX_GRANTS[action]
    if damage == "sg-six-stale":
        checkout["ifcnt"]["r"][1] += 1
    elif damage == "sg-wrong-grant":
        candidate["artifact_sha256"] = contract.SIX_DRIVER_IMAGE if mode == "2097" else contract.TIMING_IMAGE
    assert (campaign.run() == 0) == (damage is None)
    assert campaign.calls == ["initial-status", "sync", "validate", "lock-check", action, "final-status"]
