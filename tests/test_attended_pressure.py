from collections import deque
from contextlib import redirect_stdout
from datetime import datetime, timedelta, timezone
import json
import io
import os
from pathlib import Path
import socket
import subprocess
import sys
import time
from types import SimpleNamespace
from uuid import uuid4

import pytest

from test_hil_safe_pilot import bench, pilot, contract, control, firmware
from test_pressure_cadence_report import report as cadence_report
from test_timed_safe_pilot import campaign
from test_run_selftest_trace import (_bye_ack, _bye_done, _hello_ack, _queue_ack,
                                    _selftest_done, _selftest_result_metrics)
from tools import attended_pressure as attended


class PressurePort:
    """Replace only the serial device; the collector uses real frames and its real session DB."""
    def __init__(self, rows, fault, stop):
        self.rows, self.fault, self.stop = rows, fault, stop
        self.uart = attended.uart
        self.frames = deque()
        self.starts = []
        self.resumes = 0
        self.aborts = 0
        self.pending_stop = None

    def __enter__(self):
        return self

    def __exit__(self, *_):
        pass

    def read(self, size):
        if self.pending_stop:
            self.stop(self.pending_stop)
            self.pending_stop = None
        if not self.frames:
            raise OSError("simulated UART loss")
        frame = self.frames.popleft()
        if len(frame) > size:
            self.frames.appendleft(frame[size:])
        return frame[:size]

    def row(self, row):
        metrics = ";".join(f"{k}={v}" for k, v in row["metrics"].items())
        self.frames.append(_selftest_result_metrics(self.uart, row["test_id"], row["name"], row["pass"], metrics, self.run))

    def progress(self, stage):
        self.row(dict(test_id=0, name="selftest_progress", metrics=dict(kind="progress", stage=stage), **{"pass": True}))

    def write(self, data):
        u = self.uart
        cmd, seq = data[2:4]
        fields = u.parse_tlvs(data[4:-2])
        number = int.from_bytes(fields[u.TAG_SEQ32], "little")
        if cmd == u.CMD_HELLO:
            self.frames.append(_hello_ack(u, u.SELFTEST_TRANSPORT_CAPS))
        elif cmd == u.CMD_SELFTEST_START:
            self.run = int.from_bytes(fields[u.TAG_RUN_ID], "little")
            assert int.from_bytes(fields[u.TAG_P3], "little") == 2149 and fields[u.TAG_P2] == bytes([0])
            full = bool(fields[u.TAG_P1][0])
            self.starts.append("FULL" if full else "SAFE")
            self.frames.append(_queue_ack(u, seq, number, u.ACK_RESULT_ACCEPTED))
            self.row(self.rows[0])
            boot = self.rows[1]
            if full and self.fault == "boot":
                boot = dict(boot, metrics={"boot": 999})
            self.row(boot)
            if full:
                self.progress("pressure_session_ready")
            else:
                self.row(dict(test_id=2149, name="pressure_session_probe", **{"pass": True},
                              metrics=dict(selector=2149, actuated=int(self.fault == "probe"))))
                self.frames.append(_selftest_done(u, self.run, 3, 3))
        elif cmd == u.CMD_RESUME:
            assert seq == 0x7c and number == self.run
            self.resumes += 1
            if self.resumes in (1, 2):
                stage = "home" if self.resumes == 1 else "pressure"
                if self.fault in (f"revoke-{stage}", f"expire-{stage}"):
                    self.pending_stop = self.fault
                self.progress("valve_char_reg_home" if stage == "home" else "trace_wait_ready")
            elif self.fault != "uart-loss":
                for row in self.rows[2:]:
                    self.row(row)
                self.frames.append(_selftest_done(u, self.run, 24, 24))
        elif cmd == u.CMD_SELFTEST_ABORT:
            self.aborts += 1
            self.frames.clear()
            self.frames.append(_selftest_done(u, self.run, 2, 2, aborted=True))
        elif cmd == u.CMD_GOODBYE:
            self.frames.extend([_bye_ack(u, seq), _bye_done(u, seq, number)])
        else:
            pytest.fail(f"Unexpected control command {cmd}")
        return len(data)


@pytest.mark.parametrize("fault", [None, "probe", "boot", "revoke-home", "revoke-pressure",
                                   "expire-home", "expire-pressure", "uart-loss"])
def test_attended_dispatch_to_release(pilot, bench, cadence_report, monkeypatch, fault):
    key = str(uuid4())
    root = pilot.root / "control"
    offset = [0]
    def stop(reason):
        if reason.startswith("expire"):
            offset[0] = 1850  # Enter the ten-minute reserve of the 40-minute grant.
        else:
            control.hil_request_close(root, key)

    rows = cadence_report["results"]
    stamp = contract.pilot_build_stamp(pilot.corrected)
    rows[0]["metrics"].update(build_epoch=stamp, attended_2104=1)
    rows[1]["metrics"]["boot"] = 1
    port = PressurePort(rows, fault, stop)
    monkeypatch.setattr(attended.uart.serial, "Serial", lambda *a, **k: port)
    monkeypatch.setattr(attended.hil, "hil_clock", lambda: time.monotonic() + offset[0])
    monkeypatch.setattr(attended.hil, "hil_boot_id", lambda: "test-boot")
    monkeypatch.setattr(attended.hil, "hil_control_root", lambda: root)
    monkeypatch.setattr(attended.os, "getppid", os.getpid)
    monkeypatch.setitem(pilot.worker, "LC001_UART", str(pilot.port))
    monkeypatch.setitem(pilot.worker, "watch_attendance", lambda *_: None)
    previous = pilot.worker["run"]
    def worker_run(command, **kwargs):
        if any(str(part).endswith("attended_pressure.py") for part in command):
            assert command[:3] == ["/usr/bin/setpriv", "--no-new-privs", "--"]
            assert "LABCRAFT_DFU_PERMIT" not in kwargs["env"]
            monkeypatch.setenv("LABCRAFT_PRESSURE_PERMIT", kwargs["env"]["LABCRAFT_PRESSURE_PERMIT"])
            try:
                with redirect_stdout(io.StringIO()):
                    code = attended.collect(key, Path(command[-1]))
            except (ValueError, OSError) as exc:
                return subprocess.CompletedProcess(command, 1, "", str(exc))
            return subprocess.CompletedProcess(command, code, "", "")
        result = previous(command, **kwargs)
        if "bash" in command:
            out = Path(command[command.index("--report") + 1])
            if out.parent.name == "candidate-1":
                raw = json.loads(out.read_bytes())
                row = next(r for r in raw["results"] if r["test_id"] == 1006)
                row["metrics"]["attended_2104"] = 1
                out.write_text(json.dumps(raw))
        return result
    monkeypatch.setitem(pilot.worker, "run", worker_run)
    expiry = (datetime.now(timezone.utc) + timedelta(minutes=40)).isoformat()
    code, _, report = pilot.attempt("--action", "attended-2104", "--candidate-commit", pilot.commit,
        "--attended-2104-id", key, "--attended-confirmation", contract.ATTENDED_2104,
        "--pilot-machine-uuid", pilot.uuid, "--execute", "--bench-mode", "--pilot-expires-utc", expiry)
    remote = report["remote_roundtrip"]
    assert (code == 0) == (fault is None), remote.get("attended_2104", remote)
    assert port.starts == (["SAFE"] if fault == "probe" else ["SAFE", "FULL"]), remote
    if fault in ("probe", "boot"):
        assert port.resumes == 0
    if fault and fault.startswith(("revoke", "expire")):
        assert port.aborts == 1 and port.resumes == (1 if "home" in fault else 2)
    assert len(pilot.downloads) == 2 and pilot.dispatched == [pilot.corrected, pilot.release]
    assert remote["final_evidence_verified"] and remote["final_firmware_role"] == "released"
    assert [s["safe_validation"]["result_count"] for s in remote["stages"]] == [30, 30]
    assert bench[0][-1] == "leave"
    with pytest.raises(RuntimeError, match="already claimed"):
        pilot.dispatch(request=pilot.last_request)
    assert len(pilot.downloads) == 2
    for change in ({"attended_confirmation": ""}, {"action": "safe-pilot"}, {"attended_2104_id": str(uuid4())},
                   {"comparison_leg": 1}, {"bench_mode": False}, {"expected_commit": "a" * 40}):
        with pytest.raises(ValueError):
            pilot.worker["session_grant"](dict(pilot.last_request, **change))


@pytest.mark.parametrize("loss", ["eof", "silent"])
def test_windows_attendance_loss_revokes_owner_without_another_request(pilot, monkeypatch, loss):
    root = pilot.root / "control"
    key = str(uuid4())
    grant = {"restore_on_close": True, "candidates": [], "max_attempts": 0}
    sender, receiver = socket.socketpair()
    with sender, receiver, control.PiHilSession.open(root, key, grant, boot="test-boot", clock=time.monotonic,
            duration=900, reserve=600, recovery_binding={"release": ["r", "s"]}) as owner:
        # Windows socket handles use recv instead of Linux's read(2).
        monkeypatch.setitem(pilot.worker, "os", SimpleNamespace(read=lambda fd, n: receiver.recv(n)))
        sender.sendall(b".")
        pilot.worker["watch_attendance"](root, key, receiver.fileno())
        assert not owner.closing()
        if loss == "eof":
            sender.shutdown(socket.SHUT_WR)
        deadline = time.monotonic() + 5
        while not owner.closing() and time.monotonic() < deadline:
            time.sleep(0.01)
        assert owner.closing()
        owner.finish({"status": "failed"}, verified=True)


def test_uncertain_uart_start_is_consumed_before_write(tmp_path, monkeypatch):
    key = str(uuid4())
    grant = {"restore_on_close": True, "candidates": [], "max_attempts": 0}
    monkeypatch.setattr(attended.hil, "hil_boot_id", lambda: "test-boot")
    monkeypatch.setattr(attended.hil, "hil_clock", time.monotonic)
    monkeypatch.setattr(attended.os, "getppid", os.getpid)
    with control.PiHilSession.open(tmp_path, key, grant, boot="test-boot", clock=time.monotonic,
            duration=900, reserve=600, recovery_binding={"release": ["r", "s"]}) as owner:
        token = attended.issue(owner, "candidate", 3, 50)
        scope = attended.PressureSession(owner.conn, key, token)
        scope.start(len, b"probe", 51, "SAFE")
        scope.probe_run = 51
        def broken_wire(frame):
            raise OSError("lost after send")
        with pytest.raises(OSError):
            scope.start(broken_wire, b"full", 52, "FULL")
        with pytest.raises(ValueError, match="already used"):
            scope.start(lambda frame: pytest.fail("repeated FULL"), b"full", 53, "FULL")


def test_single_windows_command_collects_and_checks_open_air_timing(campaign, cadence_report):
    from tools.pressure_cadence_report import analyze
    remote = campaign.pilot["remote_roundtrip"]
    campaign.args.open_air_candidate = remote["stages"][0]["source_commit"]
    campaign.args.attended_confirmation = contract.ATTENDED_2104
    remote["stages"] = [remote["stages"][0], remote["stages"][-1]]
    cadence_report["results"][2]["metrics"]["home_ms"] = 1570
    remote["attended_2104"] = {"status": "passed", "flash_count": 0, "pressure_report": cadence_report,
        "pressure_validation": dict(analyze(cadence_report), report_sha256="sha"), "collector_evidence": {"sha256": "sha"}}
    assert campaign.run() == 0
    assert campaign.calls == ["initial-status", "sync", "validate", "lock-check", "attended-2104", "final-status"]
    assert campaign.result()["attended_2104"]["home_ms"] == 1570


def test_windows_sender_streams_live_attendance_after_worker_source(monkeypatch):
    # Run the same pipe bootstrap in a real child Python process, with no SSH or device.
    original_popen = subprocess.Popen
    def local(command, **options):
        assert command[0] == "ssh" and command[-4:-2] == ["-u", "-c"]
        assert command[-2][0] == command[-2][-1] == "'"
        return original_popen([sys.executable, "-u", "-c", command[-2][1:-1], command[-1]], **options)
    monkeypatch.setattr(subprocess, "Popen", local)
    monkeypatch.setattr(firmware, "REMOTE_FIRMWARE_ROUNDTRIP",
        "import json, sys\nprint(json.dumps({'heartbeat': sys.stdin.buffer.read(1).decode()}))")
    assert firmware.run_remote_roundtrip(pi_host="offline.invalid", pi_user="fixture", identity_file=None,
        request={"action": "attended-2104", "bench_mode": True}, timeout_seconds=10) == {"heartbeat": "."}
