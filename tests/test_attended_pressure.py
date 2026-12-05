from collections import deque
from contextlib import redirect_stdout
from datetime import datetime, timedelta, timezone
import base64
import hashlib
import json
import io
import os
from pathlib import Path
import socket
import struct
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
                                    _selftest_done, _selftest_result_metrics, _selftest_result_trace)
from tools import attended_pressure as attended
from tools import pressure_cadence_report as cadence


def trace_frames(run, sc=9, ec=11, fault=None):
    u = attended.uart
    frames = []
    for kind, fmt, records in (
        (u.TRACE_KIND_SAMPLES, u.TRACE_FORMAT_SAMPLE_V1, [struct.pack("<H18x", i) for i in range(sc)]),
        (u.TRACE_KIND_EVENTS, u.TRACE_FORMAT_EVENT_V1, [struct.pack("<H6x", i) for i in range(ec)]),
    ):
        stream = b"".join(records)
        chunks = [stream[offset:offset + 80] for offset in range(0, len(stream), 80)]
        for i, chunk in enumerate(chunks):
            if fault == "missing" and kind == u.TRACE_KIND_SAMPLES and i == 1:
                continue
            args = (u, 2104, cadence.TRACE_NAME, kind, fmt, i, len(chunks))
            frames.append(_selftest_result_trace(*args, chunk, run))
            if fault == "conflict" and kind == u.TRACE_KIND_EVENTS and i == 0:
                frames.append(_selftest_result_trace(*args, bytes([255]) + chunk[1:], run))
    return frames


@pytest.mark.parametrize(("samples", "events"), [(1, 1), (9, 11), (512, 192)])
def test_trace_replay_reorders_and_deduplicates_without_losing_records(cadence_report, samples, events):
    cadence_report["results"][0]["metrics"]["trace_2104"] = 1
    cadence_report["results"][3]["metrics"].update(sc=samples, ec=events)
    frames = trace_frames(cadence_report["run_id"], samples, events)
    cadence_report["trace_frames_hex"] = [frame[2:-2].hex() for frame in [*reversed(frames), frames[0]]]
    artifact = cadence.decode_export(cadence_report)
    assert [row["dt_ms"] for row in artifact["samples"]] == list(range(samples))
    assert [row["dt_ms"] for row in artifact["events"]] == list(range(events))


@pytest.mark.parametrize("changes", [
    {"run_id": 24}, {"test_id": 2110}, {"name": "wrong"}, {"trace_kind": 99}, {"trace_format": 99},
    {"chunk_total": 2}, {"chunk_index": 1}, {"payload_raw": bytes(19)},
])
def test_trace_replay_rejects_wrong_identity_and_chunk_metadata(cadence_report, changes):
    uart = attended.uart
    run = cadence_report["run_id"]
    cadence_report["results"][0]["metrics"]["trace_2104"] = 1
    cadence_report["results"][3]["metrics"].update(sc=1, ec=1)
    frames = trace_frames(run, 1, 1)
    header = dict(test_id=2104, name=cadence.TRACE_NAME, trace_kind=uart.TRACE_KIND_SAMPLES,
                  trace_format=uart.TRACE_FORMAT_SAMPLE_V1, chunk_index=0, chunk_total=1,
                  payload_raw=bytes(20), run_id=run)
    header.update(changes)
    frames[0] = _selftest_result_trace(uart, **header)
    cadence_report["trace_frames_hex"] = [frame[2:-2].hex() for frame in frames]
    with pytest.raises(ValueError):
        cadence.decode_export(cadence_report)


@pytest.mark.parametrize(("samples", "events"), [(0, 1), (1, 0), (513, 1), (1, 193), (2, 1)])
def test_trace_replay_requires_exact_nonzero_recorder_counts(cadence_report, samples, events):
    cadence_report["results"][0]["metrics"]["trace_2104"] = 1
    cadence_report["results"][3]["metrics"].update(sc=samples, ec=events)
    cadence_report["trace_frames_hex"] = [f[2:-2].hex() for f in trace_frames(cadence_report["run_id"], 1, 1)]
    with pytest.raises(ValueError):
        cadence.decode_export(cadence_report)


class PressurePort:
    """Replace only the serial device; the collector uses real frames and its real session DB."""
    def __init__(self, rows, fault, stop, scope=attended.PressureSession):
        self.scope = scope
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
            full = bool(fields[u.TAG_P1][0])
            assert int.from_bytes(fields[u.TAG_P3], "little") == self.scope.selector
            assert fields[u.TAG_P2] == bytes([int(full and self.scope.selector == 2149)])
            self.starts.append("FULL" if full else "SAFE")
            self.frames.append(_queue_ack(u, seq, number, u.ACK_RESULT_ACCEPTED))
            build = self.rows[0]
            if full and self.fault == "changed-capability":
                build = dict(build, metrics=dict(build["metrics"], trace_2104=0))
            self.row(build)
            boot = self.rows[1]
            if full and self.fault == "boot":
                boot = dict(boot, metrics={"boot": 999})
            self.row(boot)
            if full:
                self.progress(self.scope.ready_stage)
            else:
                self.row(dict(test_id=self.scope.selector, name=self.scope.probe_name, **{"pass": True},
                              metrics=dict(selector=self.scope.selector, actuated=int(self.fault == "probe"))))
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
                if self.scope.selector == 2149:
                    self.frames.extend(trace_frames(self.run, fault=self.fault))
                self.frames.append(_selftest_done(u, self.run, len(self.rows), len(self.rows)))
        elif cmd == u.CMD_SELFTEST_ABORT:
            self.aborts += 1
            self.frames.clear()
            self.frames.append(_selftest_done(u, self.run, 2, 2, aborted=True))
        elif cmd == u.CMD_GOODBYE:
            self.frames.extend([_bye_ack(u, seq), _bye_done(u, seq, number)])
        else:
            pytest.fail(f"Unexpected control command {cmd}")
        return len(data)


@pytest.mark.parametrize(("motion", "fault"), [
    (motion, fault) for motion in (False, True)
    for fault in (None, "probe", "boot", "revoke-home", "revoke-pressure", "expire-home", "expire-pressure", "uart-loss")
] + [(False, fault) for fault in ("old-build", "changed-capability", "missing", "conflict")])
def test_attended_dispatch_to_release(pilot, bench, cadence_report, monkeypatch, fault, motion):
    scope = attended.MotionSession if motion else attended.PressureSession
    action = "attended-2002" if motion else "attended-2104"
    confirmation = contract.ATTENDED_2002 if motion else contract.ATTENDED_2104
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
    if motion:
        rows = rows[:2] + [dict(test_id=2002, name="motion_absolute_move_bounds_full",
            metrics=dict(home=3, legs=3, normal=5, inject=2, recover=2, ep=7, stop=7, t0=2100, t1=2090, t2=2180), **{"pass": True})]
    rows[0]["metrics"].update(build_epoch=stamp, **{scope.capability: 1})
    if not motion:
        rows[0]["metrics"]["trace_2104"] = int(fault != "old-build")
        rows[3]["metrics"].update(sc=9, ec=11)
    rows[1]["metrics"]["boot"] = 1
    port = PressurePort(rows, fault, stop, scope)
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
            monkeypatch.setenv(scope.permit_env, kwargs["env"][scope.permit_env])
            try:
                with redirect_stdout(io.StringIO()):
                    code = attended.collect(key, Path(command[-2] if motion else command[-1]), scope)
                    if motion:
                        assert command[-1] == "motion-2002"
            except (ValueError, OSError) as exc:
                return subprocess.CompletedProcess(command, 1, "", str(exc))
            return subprocess.CompletedProcess(command, code, "", "")
        result = previous(command, **kwargs)
        if "bash" in command:
            out = Path(command[command.index("--report") + 1])
            if out.parent.name == "candidate-1":
                raw = json.loads(out.read_bytes())
                row = next(r for r in raw["results"] if r["test_id"] == 1006)
                row["metrics"][scope.capability] = 1
                out.write_text(json.dumps(raw))
        return result
    monkeypatch.setitem(pilot.worker, "run", worker_run)
    expiry = (datetime.now(timezone.utc) + timedelta(minutes=40)).isoformat()
    code, _, report = pilot.attempt("--action", action, "--candidate-commit", pilot.commit,
        f"--{action}-id", key, "--attended-confirmation", confirmation,
        "--pilot-machine-uuid", pilot.uuid, "--execute", "--bench-mode", "--pilot-expires-utc", expiry)
    remote = report["remote_roundtrip"]
    assert (code == 0) == (fault is None), remote.get(action.replace("-", "_"), remote)
    assert port.starts == (["SAFE"] if fault in ("probe", "old-build") else ["SAFE", "FULL"]), remote
    if not motion and fault in (None, "missing", "conflict"):
        measurement = remote["attended_2104"]
        assert measurement["pressure_report"]["trace_frames_hex"]
        if fault is None:
            trace_path = Path(measurement["pressure_trace"]["path"])
            assert hashlib.sha256(trace_path.read_bytes()).hexdigest() == measurement["pressure_trace"]["sha256"]
            trace = json.loads(trace_path.read_bytes())
            assert trace["run_id"] == port.run and trace["chunks"] == {"samples": 3, "events": 2}
        else:
            assert "pressure_trace" not in measurement
    if fault in ("probe", "boot", "old-build", "changed-capability"):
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
    other_grant = contract.ATTENDED_2104 if motion else contract.ATTENDED_2002
    for change in ({"attended_confirmation": ""}, {"attended_confirmation": other_grant},
                   {"action": "safe-pilot"}, {action.replace("-", "_") + "_id": str(uuid4())},
                   {"comparison_leg": 1}, {"bench_mode": False}, {"expected_commit": "a" * 40}):
        with pytest.raises(ValueError):
            pilot.worker["session_grant"](dict(pilot.last_request, **change))


@pytest.mark.parametrize("loss", ["eof", "timeout", "invalid_data", "read_error"])
def test_windows_attendance_loss_revokes_owner_without_another_request(pilot, monkeypatch, loss):
    root = pilot.root / "control"
    key = str(uuid4())
    grant = {"restore_on_close": True, "candidates": [], "max_attempts": 0}
    sender, receiver = socket.socketpair()
    with sender, receiver, control.PiHilSession.open(root, key, grant, boot="test-boot", clock=time.monotonic,
            duration=900, reserve=600, recovery_binding={"release": ["r", "s"]}) as owner:
        # Windows socket handles use recv instead of Linux's read(2).
        def read(fd, count):
            data = receiver.recv(count)
            if loss == "read_error" and data == b"x":
                raise OSError(5, "injected read error")
            return data
        monkeypatch.setitem(pilot.worker, "os", SimpleNamespace(read=read))
        sender.sendall(b".")
        evidence = pilot.worker["watch_attendance"](root, key, receiver.fileno())
        assert not owner.closing()
        if loss == "eof":
            # Stay live across more than one entire silence deadline.
            for _ in range(7):
                time.sleep(0.5)
                sender.sendall(b".")
            assert not owner.closing()
            sender.shutdown(socket.SHUT_WR)
        elif loss in ("invalid_data", "read_error"):
            sender.sendall(b"x")
        deadline = time.monotonic() + 5
        while not owner.closing() and time.monotonic() < deadline:
            time.sleep(0.01)
        assert owner.closing()
        assert evidence["status"] == "lost" and evidence["reason"] == loss
        assert evidence["heartbeat_bytes"] == (8 if loss == "eof" else 1)
        if loss == "timeout":
            assert evidence["seconds_since_heartbeat"] >= 3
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
        with pytest.raises(ValueError, match="Missing owner permit"):
            attended.MotionSession(owner.conn, key, token)
        scope = attended.PressureSession(owner.conn, key, token)
        scope.start(len, b"probe", 51, "SAFE")
        scope.probe_run = 51
        def broken_wire(frame):
            raise OSError("lost after send")
        with pytest.raises(OSError):
            scope.start(broken_wire, b"full", 52, "FULL")
        with pytest.raises(ValueError, match="already used"):
            scope.start(lambda frame: pytest.fail("repeated FULL"), b"full", 53, "FULL")


@pytest.mark.parametrize("damage", [None, "changed-digest", "wrong-boot", "truncated"])
def test_single_windows_command_collects_and_checks_open_air_timing(campaign, cadence_report, damage):
    remote = campaign.pilot["remote_roundtrip"]
    campaign.args.open_air_candidate = remote["stages"][0]["source_commit"]
    campaign.args.attended_confirmation = contract.ATTENDED_2104
    remote["stages"] = [remote["stages"][0], remote["stages"][-1]]
    cadence_report["results"][2]["metrics"]["home_ms"] = 1570
    stamp = remote["stages"][0]["live_build_stamp"]
    cadence_report["results"][0]["metrics"].update(trace_2104=1, build_epoch=stamp, version_len=len(stamp))
    cadence_report["results"][3]["metrics"].update(sc=9, ec=11)
    cadence_report["trace_frames_hex"] = [f[2:-2].hex() for f in trace_frames(cadence_report["run_id"])]
    digest = hashlib.sha256(cadence.trace_bytes(cadence.decode_export(cadence_report))).hexdigest()
    remote["attended_2104"] = {"status": "passed", "flash_count": 0, "pressure_report": cadence_report,
        "pressure_validation": dict(cadence.analyze(cadence_report), report_sha256="sha"), "collector_evidence": {"sha256": "sha"},
        "mcu_boot_count": 6 if damage == "wrong-boot" else 5,
        "pressure_trace": {"sha256": "bad" if damage == "changed-digest" else digest}}
    if damage == "truncated":
        cadence_report["trace_frames_hex"].pop()
    assert (campaign.run() == 0) == (damage is None)
    assert campaign.calls == ["initial-status", "sync", "validate", "lock-check", "attended-2104", "final-status"]
    if damage is None:
        assert campaign.result()["attended_2104"]["home_ms"] == 1570
        output = campaign.result()["pressure_trace"]
        assert output["samples"] == 9 and output["events"] == 11
        assert hashlib.sha256(Path(output["path"]).read_bytes()).hexdigest() == digest


@pytest.mark.parametrize("damage", [None, "inject", "recover", "normal", "ep", "stop", "t1", "boot", "reset"])
def test_windows_requires_the_ordered_motion_witnesses(campaign, cadence_report, damage):
    from tools.motion_completion_report import analyze
    raw = cadence_report
    raw["results"] = raw["results"][:2] + [dict(test_id=2002, name="motion_absolute_move_bounds_full",
        metrics=dict(home=3, legs=3, normal=5, inject=2, recover=2, ep=7, stop=7, t0=2200, t1=1910, t2=2180),
        **{"pass": True})]
    raw["results"][0]["metrics"]["motion_2002"] = 1
    raw["summary"] = dict(total=3, passed=3, failed=0)
    remote = campaign.pilot["remote_roundtrip"]
    stamp = remote["stages"][0]["live_build_stamp"]
    raw["results"][0]["metrics"].update(build_epoch=stamp, version_len=len(stamp))
    verified = analyze(raw)
    campaign.args.motion_candidate = remote["stages"][0]["source_commit"]
    campaign.args.attended_confirmation = contract.ATTENDED_2002
    remote["stages"] = [remote["stages"][0], remote["stages"][-1]]
    remote["attended_2002"] = dict(status="passed", flash_count=0, motion_report=raw,
        motion_validation=dict(verified, report_sha256="sha"), mcu_boot_count=verified["boot"], collector_evidence={"sha256": "sha"})
    if damage == "boot":
        raw["results"][1]["metrics"]["boot"] = 0
    elif damage == "reset":
        raw["reset_report"] = {"observed": True}
    elif damage:
        raw["results"][-1]["metrics"][damage] = 3501 if damage == "t1" else 0
    assert (campaign.run() == 0) == (damage is None)
    assert campaign.calls == ["initial-status", "sync", "validate", "lock-check", "attended-2002", "final-status"]
    if not damage:
        assert campaign.result()["attended_2002"]["terminal_cycles"] == [2200, 1910, 2180]


def test_coalesced_first_heartbeat_reaches_fd_and_truncated_source_never_runs():
    packet = base64.b64encode(b"import os; print(os.read(0, 8).hex())")
    command = [sys.executable, "-u", "-c", firmware.attended_worker_bootstrap(len(packet))]
    healthy = subprocess.run(command, input=packet + b"..", capture_output=True, timeout=5, check=True)
    assert healthy.stdout.strip() == b"2e2e"
    torn = subprocess.run(command, input=packet[:-1], capture_output=True, timeout=5)
    assert torn.returncode != 0 and not torn.stdout and b"Incomplete firmware worker source" in torn.stderr


def test_windows_sender_reserves_heartbeat_for_owner_across_helpers(monkeypatch):
    # Run the same pipe bootstrap in a real child Python process, with no SSH or device.
    original_popen = subprocess.Popen
    def local(command, **options):
        assert command[0] == "ssh" and command[-4:-2] == ["-u", "-c"]
        assert command[-2][0] == command[-2][-1] == "'"
        return original_popen([sys.executable, "-u", "-c", command[-2][1:-1], command[-1]], **options)
    monkeypatch.setattr(subprocess, "Popen", local)
    # Use the production sender, SSH bootstrap and Pi subprocess helper. Only
    # substitute the SSH executable and the hardware-facing worker entry point.
    source, _ = firmware.REMOTE_FIRMWARE_ROUNDTRIP.rsplit('if __name__ == "__main__":', 1)
    source += """
reader = [sys.executable, "-c", "import sys; print(sys.stdin.buffer.read(7).decode())"]
reads = [run(reader, owned_group=group).stdout.strip() for group in (False, True)]
print(json.dumps({"helper_reads": reads, "owner": sys.stdin.buffer.read(2).decode()}))
"""
    monkeypatch.setattr(firmware, "REMOTE_FIRMWARE_ROUNDTRIP", source)
    sent = {}
    observed = firmware.run_remote_roundtrip(pi_host="offline.invalid", pi_user="fixture", identity_file=None,
        request={"action": "safe-pilot", "app_mcu_id": str(uuid4()), "bench_mode": True},
        timeout_seconds=15, attendance_trace=sent)
    assert observed == {"helper_reads": ["", ""], "owner": ".."}
    assert sent["heartbeat_bytes"] >= 2 and sent["max_gap_s"] > 0
