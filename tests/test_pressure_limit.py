"""Offline replay of the two independent, attended limit profiles."""
from contextlib import closing, redirect_stdout
from datetime import datetime, timedelta, timezone
import hashlib
import io
import os
from pathlib import Path
import subprocess
import time
import json
import sqlite3
import struct
from types import SimpleNamespace
from uuid import uuid4

import pytest

import test_attended_pressure as fake
from test_hil_safe_pilot import pilot, bench
from test_pressure_cadence_report import report
from test_attended_pressure import reduced_rows, _selftest_result_trace
from test_production_service import serial_fixture, simulated_permit
from tools import attended_pressure, hil_pilot_contract as contract, pressure_cadence_report as cadence
from tools.qualification import app_mcu_session, production_service as service


def staged(raw, port, switch):
    rows = raw["results"]
    reduced_rows(rows, port)
    del rows[7:]
    raw["summary"] = dict(total=7, passed=7, failed=0)
    build = rows[0]["metrics"]
    del build["h_port"], build["home_2104"]
    build.update(attended_2104=1, limit_2104=1, l_port=port)
    trip = 86800 if switch else 100000
    at = 2**32 - 100
    target, width = (2075, 3000) if port else (2512, 1300)
    rows[3]["metrics"] = dict(idle=1, complete=1, count=93, done=93, sc=2, ec=8, fault=0, phase=8,
                              after=90, min_us=50000, age=12, run=8800, stage=70000, origin=1+int(switch))
    for i, row in enumerate(rows[4:]):
        row["metrics"] = dict(ch=port, pos=6100 + i * 50, start=3700 + i * 50,
                              start_us=(i * 50000 - 15000) % 2**32, age=5)
    rows[4]["metrics"].update(ambient=1610, move=13000, setup=1100, settled=target, first=77000,
                              stop=trip, trip=trip, at=at)
    rows[5]["metrics"].update(raw=int(switch), edge=trip if switch else 0, edge_at=at-17 if switch else 0,
                              step=int(not switch), limit=0 if switch else trip, limit_at=0 if switch else at-3,
                              confirm=int(switch), release=1)
    rows[6]["metrics"].update(pause=1, vent=1, seek=trip+1200, rel=400, end=100, close=3400,
                              ready=3650, sample=target, fresh=6)
    raw["trace_frames_hex"] = [frame[2:-2].hex() for frame in staged_frames(raw["run_id"], target, width)]
    return raw


def staged_frames(run, target, width):
    u = attended_pressure.uart
    samples = b"".join(struct.pack("<5H10x", tick, v, v, v, target) for tick, v in [(3510, 1620), (3750, target)])
    events = bytes(8) + b"".join(struct.pack("<HBBHH", 3800+i*50+3*j, 2+j, 0, width, target)
                                 for i in range(3) for j in (0, 1)) + struct.pack("<HB5x", 3920, 1)
    return [
        _selftest_result_trace(u, 2104, cadence.TRACE_NAME, kind, fmt, 0, 1, stream, run)
        for kind, fmt, stream in [(u.TRACE_KIND_SAMPLES, u.TRACE_FORMAT_SAMPLE_V1, samples),
                                  (u.TRACE_KIND_EVENTS, u.TRACE_FORMAT_EVENT_V1, events)]]


@pytest.mark.parametrize("port", [0, 1])
@pytest.mark.parametrize("switch", [True, False])
def test_replay_either_natural_origin_including_tick_wrap(report, port, switch):
    raw = staged(report, port, switch)
    trace = cadence.decode_export(raw)
    assert trace["completed_timers"] == 93
    assert trace["staged_limit"]["origin"] == ("switch" if switch else "step")
    assert trace["staged_limit"]["channel"] == ("print", "refuel")[port]
    assert trace["staged_limit"]["recovery_ms"] == 250
    setup = raw["results"][4]["metrics"]
    recovery = raw["results"][6]["metrics"]
    target, band = (2075, 8) if port else (2512, 44)
    for value in (target - band, target + band, 2070 if port else 2507):
        setup["settled"] = value
        cadence.decode_export(raw)
    for value in (target - band - 1, target + band + 1):
        setup["settled"] = value
        with pytest.raises(ValueError, match="Incomplete staged travel"):
            cadence.decode_export(raw)
    setup["settled"] = target
    recovery["sample"] = 2066 if port else 2507
    with pytest.raises(ValueError, match="fresh recovery"):
        cadence.decode_export(raw)
    recovery["sample"] = target
    raw["trace_frames_hex"].pop()
    with pytest.raises(ValueError):
        cadence.decode_export(raw)


@pytest.mark.parametrize("row,key,value", [
    (0, "l_port", 0), (0, "timer_2104", 1), (2, "trace_ch", 0), (2, "r_end", 0), (3, "min_us", 49999),
    (3, "count", 94), (3, "done", 92), (3, "idle", 0), (3, "after", 0), (3, "origin", 1), (3, "age", 21),
    (3, "run", 80001), (3, "fault", 7), (3, "stage", 69999), (4, "ambient", 2050), (4, "settled", 1600),
    (4, "move", 27000), (4, "setup", 99), (4, "setup", 15002), (4, "first", 95000),
    (4, "trip", 99999), (5, "raw", 0), (5, "confirm", 0), (5, "step", 1),
    (5, "edge", 100000), (5, "release", 0), (5, "pos", 20000), (5, "start_us", 34000),
    (6, "vent", 0), (6, "pause", 0), (6, "ready", 3405), (6, "sample", 1610), (6, "seek", 0),
    (6, "end", 50), (6, "ch", 0), (6, "age", 21)])
def test_bad_staged_witness(report, row, key, value):
    staged(report, 1, True)["results"][row]["metrics"][key] = value
    with pytest.raises(ValueError):
        cadence.analyze(report)


def test_grant_image_and_live_channel_must_all_match(monkeypatch, report):
    request = dict(attended_2104_id=str(uuid4()), bench_mode=True, staged_home="refuel",
                   attended_confirmation=contract.pressure_confirmation(1, False, "refuel"))
    assert contract.fixture_grant("attended-2104", request)
    for change in (dict(staged_home=None), dict(pressure_trains=2), dict(reduced_home=True),
                   dict(staged_home="print"), dict(attended_confirmation=contract.ATTENDED_2104)):
        with pytest.raises(ValueError):
            contract.fixture_grant("attended-2104", dict(request, **change))
    data = b"pressure_session_probe;trace_2104=1;pr_qual=1;limit_2104=1;l_port=1"
    monkeypatch.setitem(contract.STAGED_IMAGES, "refuel", hashlib.sha256(data).hexdigest())
    contract.check_pressure_profile(data, 1, False, "refuel")
    for port in (None, "print"):
        with pytest.raises(ValueError):
            contract.check_pressure_profile(data, 1, False, port)
    db = sqlite3.connect(":memory:")
    owner = SimpleNamespace(conn=db, id="one")
    rows = staged(report, 1, False)["results"][:2]
    token = attended_pressure.issue(owner, rows[0]["metrics"]["build_epoch"], 5, 2, staged_home="refuel")
    session = attended_pressure.PressureSession(db, owner.id, token)
    session.witnesses(rows)
    rows[0]["metrics"]["l_port"] = 0
    with pytest.raises(ValueError):
        session.witnesses(rows)


def test_passive_window_receipt_and_restoration_are_required(monkeypatch, tmp_path):
    monkeypatch.setattr("tools.pi_hil_session.hil_clock", lambda: 1000.0)
    serial_fixture(monkeypatch, "switches")
    permit = simulated_permit()
    permit.db = db = sqlite3.connect(":memory:")
    permit.session = "passive"
    candidate = dict(image=contract.STAGED_IMAGES["refuel"], commit="c"*40)
    permit.binding.update(candidate)
    assert service.collect(permit, "passive", tmp_path) == 0
    assert db.execute("SELECT started FROM switch_checks").fetchone() == (None,)
    observed = json.loads((tmp_path / "production-service.json").read_bytes())
    with pytest.raises(ValueError):
        service.analyze(observed["cases"], contract.STAGED_IMAGES["print"])
    db.execute("CREATE TABLE sessions(id,state,close_requested,boot,report)")
    previous = dict(status="passed", final_evidence_verified=True, bench_exit=dict(result=dict(restored=True)),
                    production_service=dict(status="passed", service_report=observed))
    db.execute("INSERT INTO sessions VALUES('passive','closed',0,'boot',?)", (json.dumps(previous),))
    args = [db, "powered", dict(commit=candidate["commit"], sha256=candidate["image"]), "refuel", "boot"]
    assert contract.verify_switch_session(*args) == "passive"
    for i, wrong in [(2, dict(args[2], commit="a"*40)), (3, "print"), (4, "new-boot")]:
        with pytest.raises(ValueError):
            contract.verify_switch_session(*args[:i], wrong, *args[i+1:])
    previous["bench_exit"]["result"]["restored"] = False
    db.execute("UPDATE sessions SET report=?", (json.dumps(previous),))
    with pytest.raises(ValueError):
        contract.verify_switch_session(*args)


def test_switch_cue_is_exclusive_to_live_passive_observation(tmp_path, monkeypatch):
    key = str(uuid4())
    with closing(sqlite3.connect(tmp_path / "sessions.sqlite")) as db:
        db.executescript("""
            CREATE TABLE sessions(id,state,report,binding,boot,expires,close_requested);
            CREATE TABLE requests(id,kind,state,started,completed,session);
            CREATE TABLE switch_checks(session,started);
        """)
        db.execute("INSERT INTO sessions VALUES(?,?,?,?,?,?,?)", (key, "open", None, "test", "boot", 9999, 0))
        db.execute("INSERT INTO switch_checks VALUES(?,?)", (key, None))
        def simulate_status(command, *, input, **kwargs):
            assert command[-1] == key
            overrides = (f"\nhil_control_root = lambda: Path({str(tmp_path)!r})\n"
                         "hil_boot_id = lambda: 'boot'\nhil_clock = lambda: 100\n")
            with redirect_stdout(io.StringIO()) as output:
                exec(input.replace(fake.firmware.SESSION_SUPPORT, fake.firmware.SESSION_SUPPORT + overrides),
                     {"__name__": "simulated_status", "__builtins__": __builtins__})
            return subprocess.CompletedProcess(command, 0, output.getvalue(), "")
        monkeypatch.setattr(subprocess, "run", simulate_status)
        monkeypatch.setattr("sys.argv", ["test", key])
        for observe, state, revoked, boot, started, expected in [
                (False, "open", 0, "boot", 88, None), (True, "open", 0, "boot", None, None),
                (True, "open", 0, "boot", 88, 33), (True, "open", 0, "boot", 65, None),
                (True, "open", 1, "boot", 88, None), (True, "closed", 0, "boot", 88, None),
                (True, "open", 0, "other", 88, None)]:
            with db:
                db.execute("UPDATE sessions SET state=?,close_requested=?,boot=?", (state, revoked, boot))
                db.execute("UPDATE switch_checks SET started=?", (started,))
            request = dict(action="session-status", windows_transaction_id=key, observe_switches=observe)
            result = fake.firmware.run_remote_roundtrip(pi_host="offline.invalid", pi_user="test",
                                                        identity_file=None, request=request)
            assert result.get("switch_window_remaining_s") == expected


@pytest.mark.parametrize("channel,port", [("print", 0), ("refuel", 1)])
def test_staged_dispatch_after_passive_and_release(pilot, bench, monkeypatch, report, channel, port):
    """Exercise the two real session owners with simulated USB, pressure and UART."""
    passive, powered = str(uuid4()), str(uuid4())
    root = pilot.root / "control"
    image = pilot.corrected.replace(b"timer_2104=1", f"limit_2104=1;l_port={port}".encode())
    pilot.candidate = pilot.corrected = pilot.images[pilot.commit] = image
    for pins in (contract.STAGED_IMAGES, fake.contract.STAGED_IMAGES, pilot.worker["STAGED_IMAGES"]):
        monkeypatch.setitem(pins, channel, hashlib.sha256(image).hexdigest())
    monkeypatch.setattr(contract, "LC001_MACHINE_UUID", pilot.uuid)
    monkeypatch.setattr(os, "getppid", os.getpid)
    monkeypatch.setattr(attended_pressure.hil, "hil_control_root", lambda: root)
    monkeypatch.setattr(attended_pressure.hil, "hil_boot_id", lambda: "test-boot")
    monkeypatch.setattr(attended_pressure.hil, "hil_clock", time.monotonic)
    monkeypatch.setitem(pilot.worker, "LC001_UART", str(pilot.port))
    monkeypatch.setitem(pilot.worker, "watch_attendance", lambda *_: None)
    original = pilot.worker["run"]
    stamp = contract.pilot_build_stamp(image)
    def dispatch(command, **kw):
        if "tools.qualification.production_service" in command:
            with closing(sqlite3.connect(root / "sessions.sqlite")) as db:
                permit = app_mcu_session.Permit(db, passive, kw["env"]["LABCRAFT_SERVICE_PERMIT"])
                with redirect_stdout(io.StringIO()):
                    code = service.collect(permit, passive, kw["cwd"])
            return subprocess.CompletedProcess(command, code, "", "")
        if any(str(arg).endswith("attended_pressure.py") for arg in command):
            env = attended_pressure.PressureSession.permit_env
            monkeypatch.setenv(env, kw["env"][env])
            with redirect_stdout(io.StringIO()):
                code = attended_pressure.collect(powered, Path(command[-1]))
            return subprocess.CompletedProcess(command, code, "", "")
        result = original(command, **kw)
        if "bash" in command:
            path = Path(command[command.index("--report")+1])
            if path.parent.name == "candidate-1":
                raw = json.loads(path.read_bytes())
                next(r for r in raw["results"] if r["test_id"] == 1006)["metrics"]["attended_2104"] = 1
                path.write_text(json.dumps(raw))
        return result
    monkeypatch.setitem(pilot.worker, "run", dispatch)
    def common():
        return ["--bench-mode", "--execute", "--candidate-commit", pilot.commit, "--pilot-machine-uuid", pilot.uuid,
                "--pilot-expires-utc", (datetime.now(timezone.utc) + timedelta(minutes=40)).isoformat()]
    with monkeypatch.context() as patch:
        serial_fixture(patch, "switches", limit_port=port)
        code, _, receipt = pilot.attempt("--action", "safe-pilot", *common(), "--production-service-id", passive,
                                         "--attended-confirmation", contract.PRODUCTION_SERVICE_CONFIRMATION)
        assert code == 0, receipt.get("error") or receipt["remote_roundtrip"].get("production_service")
    rows = staged(report, port, True)["results"]
    if channel == "print":
        rows[4]["metrics"]["settled"] = 2507
    rows[0]["metrics"]["build_epoch"] = stamp
    rows[1]["metrics"]["boot"] = len(pilot.dispatched) + 1  # Passive image and restoration each booted.
    serial = fake.PressurePort(rows, None, None)
    monkeypatch.setattr(attended_pressure.uart.serial, "Serial", lambda *a, **k: serial)
    def frames(run, **kwargs):
        return staged_frames(run, 2075, 3000) if port else staged_frames(run, 2512, 1300)
    monkeypatch.setattr(fake, "trace_frames", frames)
    code, _, receipt = pilot.attempt("--action", "attended-2104", *common(), "--attended-2104-id", powered,
        "--staged-home", channel, "--attended-confirmation", contract.pressure_confirmation(1, False, channel))
    remote = receipt["remote_roundtrip"]
    assert code == 0, receipt.get("error") or remote.get("attended_2104")
    assert pilot.dispatched == [image, pilot.release, image, pilot.release]
    assert [step for step in bench[0] if step != "status"] == ["enter", "leave", "enter", "leave"]
    assert remote["final_firmware_role"] == "released" and remote["final_evidence_verified"]
    assert [s["safe_validation"]["result_count"] for s in remote["stages"]] == [30, 30]
    assert serial.starts == ["SAFE", "FULL"]
    replay = fake.runner.replay_pressure_trains(remote["attended_2104"], 1, stamp, pilot.root, staged_home=channel)
    assert replay[0]["timing"]["staged_limit"]["origin"] == "switch"
    assert replay[0]["timing"]["staged_limit"]["channel"] == channel
