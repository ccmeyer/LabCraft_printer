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
from test_passive_startup import bind_startup, simulate_startup
from test_timed_safe_pilot import campaign, runner
from test_run_selftest_trace import (_bye_ack, _bye_done, _hello_ack, _queue_ack,
                                    _selftest_done, _selftest_result_metrics, _selftest_result_trace)
from tools import attended_pressure as attended
from tools import pressure_cadence_report as cadence


def trace_frames(run, sc=9, ec=11, fault=None, home_port=None):
    u = attended.uart
    frames = []
    samples = [struct.pack("<H18x", i) for i in range(sc)]
    events = [struct.pack("<H6x", i) for i in range(ec)]
    if home_port is not None:
        target, width = (2075, 3000) if home_port else (2512, 1300)
        samples[4] = struct.pack("<5H10x", 2000, 1650, 1650, 1650, target)
        events = [struct.pack("<H6x", 0)]
        for i in range(10):
            tick = i * 50 + home_port * 25 + (3000 if i >= 3 else 0)
            events.append(struct.pack("<HBBHH", tick, 2, 0, width, target))
            events.append(struct.pack("<HBBHH", tick + 3, 3, 0, width, target))
        events.append(struct.pack("<HB5x", 3600, 1))
    for kind, fmt, records in (
        (u.TRACE_KIND_SAMPLES, u.TRACE_FORMAT_SAMPLE_V1, samples),
        (u.TRACE_KIND_EVENTS, u.TRACE_FORMAT_EVENT_V1, events),
    ):
        stream = b"".join(records)
        chunks = [stream[offset:offset + 80] for offset in range(0, len(stream), 80)]
        for i, chunk in enumerate(chunks):
            if fault == "missing" and kind == u.TRACE_KIND_SAMPLES and i == 1:
                continue
            args = (u, 2104, cadence.TRACE_NAME, kind, fmt, i, len(chunks))
            frames.append(_selftest_result_trace(*args, chunk, run, passed=fault != "reduced-guard"))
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
                    self.frames.extend(trace_frames(self.run, fault=self.fault,
                                                   home_port=self.rows[0]["metrics"].get("h_port")))
                failed = sum(not row["pass"] for row in self.rows)
                self.frames.append(_selftest_done(u, self.run, len(self.rows), len(self.rows)-failed, failed))
        elif cmd == u.CMD_SELFTEST_ABORT:
            self.aborts += 1
            self.frames.clear()
            self.frames.append(_selftest_done(u, self.run, 2, 2, aborted=True))
        elif cmd == u.CMD_GOODBYE:
            if self.fault == "perf-bad-bye" and self.starts == ["SAFE"]:
                number += 1
            self.frames.extend([_bye_ack(u, seq), _bye_done(u, seq, number)])
        else:
            pytest.fail(f"Unexpected control command {cmd}")
        return len(data)


def reduced_rows(rows, port):
    build = rows[0]["metrics"]
    build.pop("timer_2104", None)
    build.update(home_2104=1, h_port=port, trace_2104=1, pr_qual=1)
    rows[2]["metrics"].update(home_ms=1120, trace_ch=port,
        p_pos=1200, p_seek=1400, p_rel=400, p_ms=175, r_pos=1100, r_seek=1250, r_rel=800, r_ms=302,
        p_end=100, r_end=100)
    rows[3]["metrics"].update(pm=5, p1=18, p5=75, rm=7, r1=19, r5=38, sc=9, ec=22)
    base = (11500, 6200)
    for i, pulse in enumerate(rows[4:]):
        m = pulse["metrics"]
        m.update(pos=base[i % 2] + i // 2 * 55, vent=0)
        # Trigger after three pairs, wrapping both clocks during the return stroke.
        elapsed = i * 25 + (3000 if i >= 6 else 0)
        m["first"] = m["due"] = (elapsed - 214) % 2**32
        m["start"] = (elapsed - 200) % 2**32
        m["start_us"] = ((elapsed - 180) * 1000) % 2**32
    rows[4]["metrics"].update(h_after=6, h_limit=base[port]+120, h_pos=base[port]+141)
    rows[5]["metrics"].update(h_trip=2**32-70, h_pause=1)
    rows[6]["metrics"].update(h_close=1620, h_vent=1)
    rows[7]["metrics"].update(h_ready=2960 if port else 2940, h_age=4)
    rows[8]["metrics"].update(h_raw=(2512, 2075)[port], h_from=base[port]+145)
    rows[9]["metrics"].update(h_seek=base[port]+155, h_end=100)
    rows[10]["metrics"].update(h_rel=800, h_ms=310)


@pytest.mark.parametrize("index,key,value", [
    (0,"h_port",0), (0,"timer_2104",1), (4,"h_after",5), (4,"h_after",18), (4,"h_limit",6321),
    (4,"h_pos",6319), (5,"h_pause",0), (6,"h_close",2951), (6,"h_vent",0), (7,"h_age",21),
    (7,"h_ready",1624), (7,"h_ready",2976), (8,"h_from",7401), (8,"h_raw",2066), (9,"h_end",0), (9,"h_seek",0),
    (10,"h_rel",401), (11,"h_ms",310), (23,"pos",7401), (10,"h_ms",None)])
def test_reduced_home_witness(cadence_report, index, key, value):
    rows = cadence_report["results"]
    reduced_rows(rows, 1)
    home = cadence.analyze(cadence_report)["automatic_home"]
    assert home["completed_pairs"] == 3 and home["home_ms"] == 1690 and home["recovery_ms"] == 1340
    assert home["partner_started_before_ready"] and home["next_selected_ms"] == 15
    if value is None:
        del rows[index]["metrics"][key]
    else:
        rows[index]["metrics"][key] = value
    with pytest.raises(ValueError):
        cadence.analyze(cadence_report)


def guard_failure(rows, port=1):
    reduced_rows(rows, port)
    rows[3]["pass"] = False
    rows[3]["metrics"] = dict(idle=1, complete=0, count=20, sc=9, ec=22, limit="guard", fault=1,
                              phase=5, after=6, why="high", ch=0, pos=13151 if port else 12751, at=3300,
                              age=6, valid=1, live=1, started=20, done=19, was=4, cap=13150 if port else 12750)


@pytest.mark.parametrize("port", [0, 1])
def test_reduced_travel_allowance_requires_refuel_trip_and_new_summary(cadence_report, port):
    rows = cadence_report["results"]
    reduced_rows(rows, port)
    rows[10]["metrics"]["pos"] = 12751
    with pytest.raises(ValueError, match="travel"):
        cadence.analyze(cadence_report)
    rows[3]["metrics"]["pcap"] = 13150
    if not port:
        with pytest.raises(ValueError, match="allowance"):
            cadence.analyze(cadence_report)
        return
    rows[10]["metrics"]["pos"] = 13150
    assert cadence.analyze(cadence_report)["completed_timers"] == 20
    for i, value in [(8, 12751), (10, 13151), (11, 7401)]:
        pulse = rows[i]["metrics"]
        old, pulse["pos"] = pulse["pos"], value
        with pytest.raises(ValueError, match="travel"):
            cadence.analyze(cadence_report)
        pulse["pos"] = old


@pytest.mark.parametrize("damage", [None, "missing", "different-run", "passing-frame", "no-export", "wrong-build"])
def test_reduced_failure_is_retained_without_admitting_success(campaign, cadence_report, damage):
    r = campaign.pilot["remote_roundtrip"]
    stage = r["stages"][0]
    campaign.args.open_air_candidate = stage["source_commit"]
    campaign.args.reduced_home = True
    campaign.args.attended_confirmation = contract.pressure_confirmation(1, True)
    campaign.failures.add("attended-2104")
    r["status"] = campaign.pilot["status"] = "failed"
    stage["artifact_sha256"] = contract.REDUCED_HOME_IMAGE
    rows = cadence_report["results"]
    guard_failure(rows)
    rows[0]["metrics"]["build_epoch"] = "other" if damage == "wrong-build" else stage["live_build_stamp"]
    cadence_report["summary"].update(failed=1, passed=23)
    frames = trace_frames(cadence_report["run_id"] + int(damage == "different-run"), home_port=1,
                          fault=None if damage == "passing-frame" else "reduced-guard")
    if damage == "missing":
        frames.pop()
    cadence_report["trace_frames_hex"] = [] if damage == "no-export" else [f[2:-2].hex() for f in frames]
    r["attended_2104"] = dict(status="failed", pressure_report=cadence_report, collector_evidence={"sha256":"sha"})
    with pytest.raises(ValueError):
        cadence.decode_export(cadence_report)
    assert campaign.run() == 2
    record = campaign.result()
    assert record["status"] == "failed" and record["final_released_state_sha256"] == "final"
    assert campaign.calls[-1] == "final-status" and campaign.calls.count("attended-2104") == 1
    if damage == "wrong-build":
        assert "pressure_failure" not in record and "Wrong channel or build" in record["pressure_failure_error"]
        return
    saved = record["pressure_failure"]
    data = Path(saved["path"]).read_bytes()
    assert hashlib.sha256(data).hexdigest() == saved["sha256"]
    failure = json.loads(data)
    assert failure["guard"]["reason"] == "high" and failure["guard"]["done"] == 19
    assert len(failure["pulses"]) == 20 and failure["status"] == "failed"
    if damage is None:
        assert failure["trace_status"] == "captured" and len(failure["samples"]) == 9 and len(failure["events"]) == 22
    else:
        assert failure["trace_status"] == ("absent" if damage == "no-export" else "unusable")
        assert "samples" not in failure


@pytest.mark.parametrize("damage", [dict(ch=3), dict(why="other"), dict(why="lease"), dict(pos=13150),
                                    dict(why="stale"), dict(started=18), dict(done=21), dict(cap=12750),
                                    dict(after=3), dict(was=5), dict(age=True)])
def test_reduced_guard_rejects_contradictory_snapshots(cadence_report, damage):
    guard_failure(cadence_report["results"])
    cadence_report["summary"].update(failed=1, passed=23)
    cadence_report["results"][3]["metrics"].update(damage)
    with pytest.raises(ValueError, match="guard"):
        cadence.failure_evidence(cadence_report)


def test_reduced_failure_after_verified_refuel_keeps_print_guard(cadence_report, campaign, tmp_path):
    receipt = campaign.pilot
    remote = receipt["remote_roundtrip"]
    stage = remote["stages"][0]
    stage["artifact_sha256"] = contract.REDUCED_HOME_IMAGE
    rows = cadence_report["results"]
    rows[0]["metrics"]["build_epoch"] = stage["live_build_stamp"]
    guard_failure(rows, port=0)
    cadence_report["summary"].update(failed=1, passed=23)
    cadence_report["trace_frames_hex"] = [f[2:-2].hex() for f in trace_frames(
        cadence_report["run_id"], home_port=0, fault="reduced-guard")]
    remote["attended_2104"] = dict(status="passed", additional_trains=[
        dict(status="failed", pressure_report=cadence_report, collector_evidence={"sha256": "sha"})])
    saved = runner.save_pressure_failure(receipt, receipt["transaction_id"], stage["source_commit"], tmp_path)
    data = json.loads(Path(saved["path"]).read_bytes())
    assert data["ordinal"] == 2 and data["guard"]["cap"] == 12750 and data["recorded_channel"] == "print"
    assert data["trace_status"] == "captured"
    with pytest.raises(FileExistsError):
        runner.save_pressure_failure(receipt, receipt["transaction_id"], stage["source_commit"], tmp_path)


def test_reduced_home_grant_is_exclusive():
    request = dict(attended_2104_id=str(uuid4()), bench_mode=True, reduced_home=True,
                   attended_confirmation=contract.pressure_confirmation(1, True))
    assert contract.fixture_grant("attended-2104", request) == request["attended_2104_id"]
    for change in (dict(reduced_home=False), dict(pressure_trains=2), dict(pressure_trains=3),
                   dict(reduced_home=1), dict(attended_confirmation=contract.ATTENDED_2104)):
        with pytest.raises(ValueError):
            contract.fixture_grant("attended-2104", dict(request, **change))
    with pytest.raises(ValueError):
        contract.fixture_grant("safe-pilot", {"reduced_home": True})
    for reduced in (True, False):
        with pytest.raises(ValueError):
            contract.check_pressure_profile(b"pressure_session_probe;trace_2104=1;pr_qual=1;home_2104=1", 1, reduced)


@pytest.mark.parametrize(("motion", "fault"), [
    (motion, fault) for motion in (False, True)
    for fault in (None, "probe", "boot", "revoke-home", "revoke-pressure", "expire-home", "expire-pressure", "uart-loss")
] + [(False, fault) for fault in ("v2", "duplicate-startup", "perf", "perf-bad-bye", "old-build", "old-timers", "changed-capability", "missing", "conflict",
                                  "series", "series-loss", "series-wrong-channel", "series-missing-capability",
                                  "series-short-gap", "series-unfinished", "reduced", "reduced-pair",
                                  "reduced-wrong-port", "reduced-early", "reduced-guard")])
def test_attended_dispatch_to_release(pilot, bench, cadence_report, monkeypatch, fault, motion):
    v2 = fault in ("v2", "duplicate-startup")
    if v2:
        digest = hashlib.sha256(pilot.corrected).hexdigest()
        monkeypatch.setitem(pilot.worker, "HIL6E_RECORDER_IMAGE", digest)
        monkeypatch.setattr(contract, "HIL6E_RECORDER_IMAGE", digest)
        monkeypatch.setenv("LABCRAFT_PASSIVE_STARTUP", "1")
        if fault == "v2":
            fault = "perf"
    scope = attended.MotionSession if motion else attended.PressureSession
    action = "attended-2002" if motion else "attended-2104"
    confirmation = contract.ATTENDED_2002 if motion else contract.ATTENDED_2104
    count = 3 if (fault or "").startswith("series") else 1
    reduced = (fault or "").startswith("reduced")
    if reduced:
        count = 2 if fault in ("reduced-pair", "reduced-early", "reduced-guard") else 1
        confirmation = contract.pressure_confirmation(count, True)
        pilot.candidate = pilot.corrected = pilot.images[pilot.commit] = pilot.corrected.replace(
            b"timer_2104=1", b"home_2104=1")
        digest = hashlib.sha256(pilot.corrected).hexdigest()
        monkeypatch.setattr(contract, "REDUCED_HOME_IMAGE", digest)
        monkeypatch.setitem(pilot.worker, "REDUCED_HOME_IMAGE", digest)
    elif count > 1:
        confirmation = contract.pressure_confirmation(count)
    key = str(uuid4())
    root = pilot.root / "control"
    offset = [0]
    def stop(reason):
        if reason.startswith("expire"):
            offset[0] = 1850  # Enter the ten-minute reserve of the 40-minute grant.
        else:
            control.hil_request_close(root, key)

    rows = cadence_report["results"]
    if fault in ("perf", "perf-bad-bye"):
        monkeypatch.setitem(pilot.worker, "M45_PRESSURE_IMAGE", hashlib.sha256(pilot.corrected).hexdigest())
        monkeypatch.setattr(attended, "time", SimpleNamespace(sleep=lambda _: None))
        monkeypatch.setitem(pilot.worker, "PERF_DRAIN_S", 0)
    stamp = contract.pilot_build_stamp(pilot.corrected)
    if motion:
        rows = rows[:2] + [dict(test_id=2002, name="motion_absolute_move_bounds_full",
            metrics=dict(home=3, legs=3, normal=5, inject=2, recover=2, ep=7, stop=7, t0=2100, t1=2090, t2=2180), **{"pass": True})]
    rows[0]["metrics"].update(build_epoch=stamp, **{scope.capability: 1})
    if not motion:
        rows[0]["metrics"]["trace_2104"] = int(fault != "old-build")
        rows[0]["metrics"]["timer_2104"] = int(fault != "old-timers")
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
            assert "LABCRAFT_PASSIVE_STARTUP" not in kwargs["env"]
            monkeypatch.setenv(scope.permit_env, kwargs["env"][scope.permit_env])
            if reduced:
                port.resumes = 0
                reduced_rows(rows, (1 + port.starts.count("FULL")) % 2)
                if fault == "reduced-wrong-port":
                    rows[0]["metrics"]["h_port"] = 0
                if fault == "reduced-early":
                    rows[7]["metrics"]["h_ready"] = 2976
                if fault == "reduced-guard":
                    guard_failure(rows)
            elif count > 1 or fault in ("perf", "perf-bad-bye"):
                ordinal = 1 + port.starts.count("FULL")
                port.resumes = 0
                rows[0]["metrics"]["pr_qual"] = int(fault != "series-missing-capability")
                rows[3]["metrics"].update(pm=5, p1=18, p5=75, rm=7, r1=19, r5=38)
                for i, pulse in enumerate(rows[4:]):
                    pulse["metrics"].update(pos=2100 + i * 100, vent=0)
                rows[2]["metrics"].update(home_ms=1120, trace_ch=ordinal % 2,
                    p_pos=1200, p_seek=1400, p_rel=400, p_ms=175, r_pos=1100, r_seek=1250, r_rel=800, r_ms=302,
                    p_end=100, r_end=100)
                if ordinal == 2 and fault == "series-loss":
                    port.fault = "missing"
                if ordinal == 2 and fault == "series-wrong-channel":
                    rows[2]["metrics"]["trace_ch"] = 1
                if ordinal == 2 and fault == "series-short-gap":
                    rows[4 + 18]["metrics"]["start_us"] = rows[4 + 17]["metrics"]["start_us"]
                if ordinal == 2 and fault == "series-unfinished":
                    rows[-1]["metrics"]["done"] = 0
            try:
                with redirect_stdout(io.StringIO()):
                    code = attended.collect(key, Path(command[-2] if motion else command[-1]), scope)
                    if motion:
                        assert command[-1] == "motion-2002"
            except (ValueError, OSError) as exc:
                return subprocess.CompletedProcess(command, 1, "", str(exc))
            return subprocess.CompletedProcess(command, code, "", "")
        result = previous(command, **kwargs)
        simulate_startup(command, kwargs, v2, fault)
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
        *(["--reduced-home"] if reduced else []),
        f"--{action}-id", key, "--attended-confirmation", confirmation, "--pressure-trains", str(count),
        "--pilot-machine-uuid", pilot.uuid, "--execute", "--bench-mode", "--pilot-expires-utc", expiry)
    remote = report["remote_roundtrip"]
    if fault == "duplicate-startup":
        assert code != 0 and not port.starts and "attended_2104" not in remote
        assert pilot.dispatched == [pilot.corrected, pilot.release]
        assert remote["final_evidence_verified"] and remote["final_firmware_role"] == "released"
        assert remote["stages"][0]["status"] == "failed"
        return
    assert (code == 0) == (fault in (None, "perf", "series", "reduced", "reduced-pair")), remote.get(action.replace("-", "_"), remote)
    if fault == "perf":
        assert remote["attended_2104"]["probe_run_id"] not in (0, port.run)
    second_failure = fault in ("series-loss", "series-wrong-channel", "series-short-gap", "series-unfinished")
    attempted = 3 if fault == "series" else 2 if second_failure or fault == "reduced-pair" else 1
    assert port.starts == (["SAFE"] if fault in ("probe", "perf-bad-bye", "old-build", "old-timers", "series-missing-capability", "reduced-wrong-port")
                           else ["SAFE", "FULL"] * attempted), remote
    if fault == "reduced-guard":
        evidence = runner.save_pressure_failure(report, key, pilot.commit, pilot.root)
        assert evidence["trace_status"] == "captured" and evidence["guard"]["pos"] == 13151
        assert "pressure_validation" not in remote["attended_2104"]
    if reduced and code == 0:
        series = remote["attended_2104"]
        with pytest.raises(ValueError, match="grant"):
            runner.replay_pressure_trains(series, count, stamp, pilot.root)
        output = runner.replay_pressure_trains(series, count, stamp, pilot.root, reduced_home=True)
        assert [trial["channel"] for trial in output] == ["refuel", "print"][:count]
        trace = cadence.decode_export(series["pressure_report"])
        trace["samples"][4]["control_pressure"] = 2075
        with pytest.raises(ValueError, match="pressure loss"):
            cadence._verify_home_trace(trace, 1)
        trace["events"][1]["value0"] = 1300
        with pytest.raises(ValueError, match="valve trace"):
            cadence._verify_home_trace(trace, 1)
    if count > 1:
        series = remote["attended_2104"]
        assert len(series.get("additional_trains", [])) == attempted - 1
        if fault == "series":
            output = runner.replay_pressure_trains(series, count, stamp, pilot.root)
            assert [trial["channel"] for trial in output] == ["refuel", "print", "refuel"]
            assert len({trial["run_id"] for trial in output}) == count
            with pytest.raises(ValueError, match="inventory"):
                runner.replay_pressure_trains(series, 2, stamp, pilot.root)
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


@pytest.mark.parametrize("count", [0, 11, -1, True, "2", None])
def test_train_count_is_bounded_and_cannot_expand_authority(count):
    with pytest.raises(ValueError):
        contract.pressure_confirmation(count)


def test_repeat_count_binds_operator_and_fixture():
    key = str(uuid4())
    request = dict(attended_2104_id=key, pressure_trains=3, bench_mode=True,
                   attended_confirmation=contract.ATTENDED_2104)
    with pytest.raises(ValueError):
        contract.fixture_grant("attended-2104", request)
    request["attended_confirmation"] = contract.pressure_confirmation(3)
    assert contract.fixture_grant("attended-2104", request) == key
    with pytest.raises(ValueError):
        contract.fixture_grant("attended-2104", dict(request, pressure_trains=4))
    with pytest.raises(ValueError):
        contract.fixture_grant("safe-pilot", request, preview=True)


def test_open_air_preflight_refuses_production_and_legacy_repetition():
    with pytest.raises(ValueError, match="trace build"):
        contract.check_pressure_profile(b"ordinary application", 1)
    developer = b"pressure_session_probe;trace_2104=1;pressure_sweep_summary_s2301"
    with pytest.raises(ValueError, match="valve timer"):
        contract.check_pressure_profile(developer, 1)
    developer += b";timer_2104=1"
    contract.check_pressure_profile(developer, 1)
    with pytest.raises(ValueError, match="Pressure profile"):
        contract.check_pressure_profile(developer, 2)
    with pytest.raises(ValueError, match="Pressure profile"):
        contract.check_pressure_profile(developer + b";pr_qual=1", 2)


@pytest.mark.parametrize("change", ["vent", "backoff", "travel", "order", "truncated", "missing",
                                    "release-time", "setup-time", "home-time"])
def test_qualification_metrics_reject_inconsistent_or_incomplete_travel(cadence_report, change):
    rows = cadence_report["results"]
    rows[0]["metrics"].update(pr_qual=1)
    home = rows[2]["metrics"]
    home.update(trace_ch=1, home_ms=1030, p_pos=10, p_seek=30, p_rel=400, p_ms=155, p_end=100,
                r_pos=15, r_seek=35, r_rel=800, r_ms=300, r_end=100)
    timing = rows[3]["metrics"]
    timing.update(pm=5, p1=10, p5=50, rm=-1, r1=-1, r5=-1)
    for pulse in rows[4:]:
        pulse["metrics"].update(pos=1000, vent=0)
    channels = cadence.analyze(cadence_report)["channels"]
    assert channels["refuel"]["positions"] == [1000] * 10
    assert channels["refuel"]["home"]["release_steps"] == 800
    assert channels["refuel"]["setup_ms"]["rise_1_count"] == -1
    assert channels["print"]["setup_ms"]["rise_5_counts"] == 50
    if change == "vent":
        rows[4]["metrics"]["vent"] = 1
    elif change == "backoff":
        home["p_rel"] = 6800
    elif change == "travel":
        rows[5]["metrics"]["pos"] = 100000
    elif change == "order":
        timing["p5"] = 1
    elif change == "truncated":
        del timing["r5"]
    elif change == "release-time":
        home["p_ms"] = 1031
    elif change == "setup-time":
        timing["r_setup"] = True
    elif change == "home-time":
        del home["home_ms"]
    else:
        del rows[-1]["metrics"]["pos"]
    with pytest.raises(ValueError):
        cadence.analyze(cadence_report)


def test_staging_screen_never_grants_motion_and_requires_independent_bounds():
    # Deliberately synthetic bounds. These numbers are not a fixture qualification.
    trace = dict(recorded_channel="refuel", run_id=3, boot=5, build_stamp="test",
                 pulse_positions={"refuel": list(range(600, 1600, 100))}, home={"r_end": 100})
    bounds = dict(proposed_position=98000, setup_allowance=1000, verified_travel=102000, stopping_allowance=500)
    def check(**changes):
        return cadence.assess_vented_staging([trace], "refuel", **{**bounds, **changes})
    evidence = check()
    assert evidence["physical_verification_required"] and evidence["maximum_observed_setup"] == 500
    assert evidence["minimum_observed_train_travel"] == 900
    for changes in (dict(verified_travel=None), dict(verified_travel=100500), dict(proposed_position=99000),
                    dict(setup_allowance=500), dict(stopping_allowance=0), dict(proposed_position=True)):
        with pytest.raises(ValueError):
            check(**changes)
    with pytest.raises(ValueError, match="duplicate"):
        cadence.assess_vented_staging([trace, trace], "refuel", **bounds)
    trace["pulse_positions"]["refuel"].reverse()
    with pytest.raises(ValueError, match="inconclusive"):
        check()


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


@pytest.mark.parametrize("damage", [None, "changed-digest", "wrong-boot", "truncated", "reduced", "reduced-missing",
                                     "v2", "v3", "v2-mismatch", "v2-review", "v2-incomplete", "v2-export", "v2-run"])
def test_single_windows_command_collects_and_checks_open_air_timing(campaign, cadence_report, damage,
                                                                  tmp_path, monkeypatch):
    remote = campaign.pilot["remote_roundtrip"]
    campaign.args.open_air_candidate = remote["stages"][0]["source_commit"]
    campaign.args.reduced_home = (damage or "").startswith("reduced")
    campaign.args.attended_confirmation = contract.pressure_confirmation(1, campaign.args.reduced_home)
    remote["stages"] = [remote["stages"][0], remote["stages"][-1]]
    cadence_report["results"][2]["metrics"]["home_ms"] = 1570
    peaks = (damage or "").startswith(("v2", "v3"))
    if peaks:
        remote["stages"][0].update(artifact_sha256=contract.HIL6E_RECORDER_IMAGE,
                                   live_build_stamp=contract.HIL6E_RECORDER_STAMP)
    if damage == "v3":
        remote["stages"][0].update(artifact_sha256=contract.HIL6E_V3_IMAGE, live_build_stamp=contract.HIL6E_V3_STAMP)
    stamp = remote["stages"][0]["live_build_stamp"]
    cadence_report["results"][0]["metrics"].update(trace_2104=1, build_epoch=stamp, version_len=len(stamp))
    cadence_report["results"][3]["metrics"].update(sc=9, ec=11)
    if damage == "reduced":
        reduced_rows(cadence_report["results"], 1)
    cadence_report["trace_frames_hex"] = [f[2:-2].hex() for f in trace_frames(
        cadence_report["run_id"], home_port=1 if damage == "reduced" else None)]
    digest = hashlib.sha256(cadence.trace_bytes(cadence.decode_export(cadence_report))).hexdigest()
    remote["attended_2104"] = {"status": "passed", "flash_count": 0, "pressure_report": cadence_report,
        "pressure_validation": dict(cadence.analyze(cadence_report), report_sha256="sha"), "collector_evidence": {"sha256": "sha"},
        "mcu_boot_count": 6 if damage == "wrong-boot" else 5,
        "pressure_trace": {"sha256": "bad" if damage == "changed-digest" else digest}}
    if damage == "truncated":
        cadence_report["trace_frames_hex"].pop()
    if peaks:
        from contextlib import nullcontext
        from tests.fakes.pressure_log import diagnostic_log
        campaign.args.capture_performance = True
        bind_startup(remote["stages"][0], 11)
        if damage == "v2-run":
            remote["stages"][0]["collector_evidence"]["run_id"] = 12
        remote["attended_2104"].update(prior_run_id=11, probe_run_id=12)
        raw = diagnostic_log([11, 12, cadence_report["run_id"]])
        if damage == "v3":
            raw = raw.replace("begin v=2", "begin v=3")
        if damage == "v2-mismatch":
            raw = raw.replace("ms=12,0,0,2", "ms=11,0,0,2")
        if damage == "v2-incomplete":
            raw = raw.replace("peak 4 ", "peak 5 ")
        if damage == "v2-export":
            raw = raw.replace("ms=32 n=3,3", "ms=32 n=3,2")
        if damage == "v2-review":
            raw = raw.replace("scan_us=210", "scan_us=5001")
        path = tmp_path / "short.log"
        path.write_bytes(raw.encode())
        monkeypatch.setattr(runner.performance, "capture", lambda *a: nullcontext(path))
    assert (campaign.run() == 0) == (damage in (None, "reduced", "v2", "v3")), campaign.result().get("error")
    if damage == "v2-run":
        assert "first candidate SAFE" in campaign.result()["error"]
    if damage in ("v2", "v3"):
        assert campaign.result()["passive_startup"] == remote["stages"][0]["passive_startup"]["details"]
        assert campaign.result()["screening"] == dict(matched_trains=1, spans_us=[475000], median_us=475000, review=[])
    if damage == "v2-mismatch":
        assert "differ from the full trace" in campaign.result()["error"]
    if damage == "v2-export":
        assert "sampling progress" in campaign.result()["error"]
    if damage == "v2-review":
        assert campaign.result()["status"] == "review" and "5001" in campaign.result()["screening"]["review"][0]
    assert campaign.calls == ["initial-status", "sync", "validate", "lock-check", "attended-2104", "final-status"]
    if damage == "reduced":
        assert campaign.result()["pressure_trace"]["timing"]["automatic_home"]["channel"] == "refuel"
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
