"""Exercise the two LC-001 app workloads with a Qt UART fake. Never open hardware."""
import copy
import hashlib
import os
from pathlib import Path
from types import SimpleNamespace
import sqlite3
import subprocess
import time
import io
from contextlib import closing, nullcontext, redirect_stdout
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest

from test_app_mcu_suite import Controller, LiveSerial, Model, _frame, _tlv, mcu, suite
from test_pressure_performance_log import log, session
from tools.qualification import app_pressure as pressure, app_pressure_report as report
from test_hil_safe_pilot import bench, pilot, contract
from test_timed_safe_pilot import campaign
from tools.qualification import app_mcu_report, app_mcu_session


class PressureBoard(LiveSerial):
    def __init__(self, fault=None):
        super().__init__()
        self.seq = self.session = 0
        self.active = [0, 0]
        self.pos = [0, 0]
        self.target = [1638, 1638]
        self.width = [0, 0]
        self.count = 0
        self.frequency = 0
        self.fault = fault
        self.sent = []

    def status(self, half):
        def field(tag, v, size=4):
            return _tlv(tag, int(v).to_bytes(size, "little"))
        data = b"".join(field(tag, self.seq) for tag in (
            mcu.TAG_CURR_CMD, mcu.TAG_LAST_CMD, mcu.TAG_LAST_ACCEPTED_CMD, mcu.TAG_LAST_RETIRED_CMD))
        data += field(mcu.TAG_TRANSPORT_PAUSED, 0, 1) + field(mcu.TAG_PAUSE_WATERMARK_REACHED, 0, 1)
        data += field(mcu.TAG_PAUSE_AFTER_CMD, 0)
        data += _tlv(mcu.TAG_REGULATOR_MOTION, mcu.REGULATOR_STATUS_V1.pack(
            1, 0, 0, 0, 0, 0, 0, 0, 0, 0, self.session, 0, 0))
        if half:
            data += field(mcu.TAG_P_POS, self.pos[0]) + field(mcu.TAG_R_POS, self.pos[1])
            data += field(mcu.TAG_ACTIVE_P, self.active[0], 2) + field(mcu.TAG_ACTIVE_R, self.active[1], 2)
        else:
            data += field(mcu.TAG_CMD_DEPTH, 0)
            data += field(mcu.TAG_DROP_TOTAL, self.count) + field(mcu.TAG_DROP_REMAIN, 0)
            data += field(mcu.TAG_DISP_FREQ, self.frequency, 2)
            for i, tags in enumerate(((mcu.TAG_PRINT_P, mcu.TAG_TAR_PRINT_P, mcu.TAG_PRINT_PW),
                                      (mcu.TAG_REFUEL_P, mcu.TAG_TAR_REFUEL_P, mcu.TAG_REFUEL_PW))):
                data += field(tags[0], self.target[i], 2) + field(tags[1], self.target[i], 2)
                data += field(tags[2], self.width[i], 2)
        return _frame(bytes([mcu.CMD_STATUS]) + data)

    def write(self, data):
        written = super().write(data)
        opcode, seq = data[2], int.from_bytes(data[6:10], "little")
        self.sent.append(opcode)

        def ack(code, extra=b""):
            return _frame(bytes([code, seq & 255]) + _tlv(mcu.ACK_TLV_SEQ32, data[6:10]) + extra)
        if opcode == mcu.GOODBYE:
            self.append_inbound(ack(mcu.BYE_ACK) + ack(mcu.BYE_DONE))
            return written
        if opcode == mcu.HELLO:
            self.session = int.from_bytes(data[18:22], "little")
            caps = mcu.REQUIRED_TRANSPORT_CAPS | mcu.TRANSPORT_CAP_REGULATOR_MOTION
            reply = ack(mcu.HELLO_ACK, _tlv(mcu.ACK_TLV_CAPABILITIES, caps.to_bytes(4, "little")))
        else:
            self.seq = seq
            reply = ack(mcu.CMD_QUEUE_ACK, _tlv(mcu.ACK_TLV_RESULT, bytes([mcu.ACK_RESULT_ACCEPTED])))
            p1 = int.from_bytes(data[12:16], "little")
            cmd = mcu.CMD_MAP
            if opcode == cmd["HOME_PR_BOTH"]:
                self.pos = [250, 250]
            for i, port in enumerate(("P", "R")):
                if opcode == cmd["REGULATE_PRESSURE_" + port]:
                    self.active[i] = 1
                    if self.fault == "drift":
                        self.pos[i] += 20
                if opcode == cmd["DEREGULATE_PRESSURE_" + port]:
                    self.active[i] = 0
                if opcode == cmd["ABSOLUTE_PRESSURE_" + port]:
                    self.target[i] = p1
                if opcode == cmd["SET_WIDTH_" + port]:
                    self.width[i] = p1
            if opcode in (cmd["REFUEL_VACUUM_ENTER"], cmd["REFUEL_VACUUM_SET_TARGET"], cmd["REFUEL_VACUUM_EXIT"]):
                self.target[1] = p1
            if opcode == cmd["DISPENSE"]:
                self.frequency = int.from_bytes(data[18:22], "little")
                self.count = 75
                reply += self.status(False)
                self.count = p1
        self.append_inbound(reply + (self.status(False) + self.status(True)) * 7)
        return written


def exercise(tmp_path, action, board=None, permit=None):
    board = board or PressureBoard()
    model = Model(profile=suite.UART_PROFILE, config_root=tmp_path / "config", experiments_root=tmp_path / "experiments",
                  calibration_memory_root=tmp_path / "memory")
    trace = suite.Trace()
    permit = permit or SimpleNamespace(binding={"action": action}, check=lambda: None, write=lambda fn: fn())
    machine = pressure.PressureMachine(model, trace, permit.write, action=action,
                                       serial_factory=lambda *a, **k: board, black_box_log_dir=tmp_path)
    controller = Controller(machine, model, profile=suite.UART_PROFILE)
    pressure.run_pressure(machine, controller, trace, permit)
    return trace.events


@pytest.mark.parametrize("action", [report.STARTUP, report.SUSTAINED])
def test_app_workload(qapp, tmp_path, action):
    events = exercise(tmp_path, action)
    checks = report.analyze(events, action)
    assert checks[-1]["name"] == "stop"
    tx = [e["command"] for e in events if e["kind"] == "tx"]
    assert (["DISPENSE", 200, 20, 0] in tx) == (action == report.SUSTAINED)
    assert (["REFUEL_VACUUM_ENTER", 764, 20000, 5000] in tx) == (action == report.STARTUP)
    for field, value in (("seq", 33), ("command", ["DISPENSE", 201, 20, 0])):
        bad = copy.deepcopy(events)
        next(e for e in bad if e["kind"] == "tx")[field] = value
        with pytest.raises(ValueError):
            report.analyze(bad, action)
    with pytest.raises(ValueError):
        report.analyze(events[:-1], action)
    with pytest.raises(ValueError):
        report.analyze(events, report.STARTUP if action == report.SUSTAINED else report.SUSTAINED)


def test_unrequested_position_stops_before_pressure(qapp, tmp_path):
    board = PressureBoard("drift")
    with pytest.raises(ValueError, match="position"):
        exercise(tmp_path, report.STARTUP, board)
    assert board.sent[-1] == mcu.GOODBYE
    assert mcu.CMD_MAP["ABSOLUTE_PRESSURE_P"] not in board.sent


def test_timeout_requests_shutdown_without_replay(qapp, tmp_path, monkeypatch):
    board = PressureBoard()
    clock = SimpleNamespace(offset=0, sleep=time.sleep)
    clock.monotonic = lambda: time.monotonic() + clock.offset
    original = pressure.issue

    def delayed(controller, name):
        result = original(controller, name)
        if name == "dispense":
            clock.offset = 31
        return result

    monkeypatch.setattr(pressure, "time", clock)
    monkeypatch.setattr(pressure, "issue", delayed)
    with pytest.raises(TimeoutError, match="dispense"):
        exercise(tmp_path, report.SUSTAINED, board)
    assert board.sent.count(mcu.CMD_MAP["DISPENSE"]) == 1
    assert board.sent[-2:] == [mcu.CMD_MAP["DISPENSE"], mcu.GOODBYE]


def test_unexpected_target_never_reaches_uart(qapp, tmp_path, monkeypatch):
    board = PressureBoard()
    original = Controller.set_absolute_print_pressure
    monkeypatch.setattr(Controller, "set_absolute_print_pressure", lambda self, value: original(self, 1.5))
    with pytest.raises(ValueError, match="Unexpected pressure frame"):
        exercise(tmp_path, report.STARTUP, board)
    assert board.sent[-1] == mcu.GOODBYE
    assert mcu.CMD_MAP["ABSOLUTE_PRESSURE_P"] not in board.sent


def test_reject_incomplete_or_mixed_evidence(qapp, tmp_path):
    events = exercise(tmp_path, report.SUSTAINED)
    with pytest.raises(ValueError, match="handshake"):
        report.analyze([events[0], *events], report.SUSTAINED)
    with pytest.raises(ValueError, match="progress"):
        report.analyze([e for e in events if e.get("drop_total") != 75], report.SUSTAINED)
    initial = [e for e in events if e["case"] == "initial" and "Pressure_P" in e]
    for e in initial:
        e["Pressure_P"] = report.PRINT
    with pytest.raises(ValueError, match="initial idle"):
        report.analyze(events, report.SUSTAINED)
    initial[0]["Regulator_motion"]["session"] = 0
    with pytest.raises(ValueError, match="wrong session"):
        report.analyze(events, report.SUSTAINED)


def perf_data(ids, pairs):
    def part(i, count):
        result = session(ids[i], i + 1, log.TASKS | (log.HOME_TASKS if i else set()))
        result = result.replace("starts=0", f"starts={count}")
        for name in ("pulseP", "pulseR", "phase"):
            n = max(0, (2 if name == "phase" else 1) * count - 1)
            gap = (25000 if name == "phase" else 50000) if n else 0
            result = result.replace(f"{name} n=1 us=3,3,3 bins=1,0,0,0,0,0",
                                    f"{name} n={n} us={gap},{gap},{gap} bins=0,0,0,0,{n},0")
        return result
    return "CP2102 /dev/ttyUSB0 55\nREADY\n" + part(0, 0) + part(1, pairs) + part(2, 0) + "CLOSED\n"


@pytest.mark.parametrize("key,change", [("starts=200", "starts=199"), ("phase n=399", "phase n=398"),
                                        ("50000,50000", "49999,50000"), ("25000,25000", "24999,25000"), ("flags=0", "flags=16"),
                                        ("rejects=0", "rejects=1"), ("generation=2", "generation=3")])
def test_refuse_bad_performance(tmp_path, key, change):
    path = tmp_path / "perf"
    path.write_bytes(perf_data([1, 2, 3], 200).replace(key, change).encode())
    with pytest.raises(ValueError):
        log.verify(path, [1, 2, 3], app_pairs=200)


@pytest.mark.parametrize("action", [report.STARTUP, report.SUSTAINED])
def test_replay_on_windows(campaign, tmp_path, qapp, monkeypatch, action):
    events = exercise(tmp_path, action)
    checks = report.analyze(events, action)
    remote = campaign.pilot["remote_roundtrip"]
    candidate = remote["stages"][0]
    candidate["artifact_sha256"] = contract.M45_RECORDER_IMAGE
    remote["stages"] = [candidate, remote["stages"][-1]]
    args = campaign.args
    args.app_action, args.app_candidate = action, candidate["source_commit"]
    args.attended_confirmation = contract.APP_PRESSURE[action]
    args.capture_performance = True
    observed = dict(status="passed", suite=report.SUITE, session=args.run_id, events=events, host_checks=checks,
                    binding=dict(action=action, commit=args.app_candidate, image=contract.M45_RECORDER_IMAGE,
                                 machine_uuid=contract.LC001_MACHINE_UUID, safe_run=11, suite=report.SUITE))
    witness = dict(run_id=12, summary=dict(passed=30, failed=0, total=30), host_checks=checks,
                   results=[{"test_id": 1041, "name": "crash_record_retained_safe", "pass": True,
                             "metrics": {"boot": 99}}])
    remote[action.replace("-", "_")] = dict(status="passed", flash_count=0, app_report=observed, mcu_boot_count=99,
        qualification_raw=witness, prior_run_id=11,
        app_report_sha256=hashlib.sha256(app_mcu_report.evidence_bytes(observed)).hexdigest())
    pairs = 0 if action == report.STARTUP else 200
    path = tmp_path / "perf"
    path.write_bytes(perf_data([11, events[0]["seq"], 12], pairs).encode())
    monkeypatch.setattr(log, "capture", lambda *a: nullcontext(path))
    assert campaign.run() == 0, campaign.result()
    assert campaign.result()["performance"]["sessions"][1]["starts"] == [pairs, pairs]


@pytest.mark.parametrize("action", [report.STARTUP, report.SUSTAINED])
@pytest.mark.parametrize("fault", [None, "revoke", "retest-reboot", "bad_trace"])
def test_app_bench_restoration(pilot, bench, qapp, tmp_path, monkeypatch, action, fault):
    key = str(uuid4())
    digest = hashlib.sha256(pilot.corrected).hexdigest()
    monkeypatch.setitem(pilot.worker, "M45_RECORDER_IMAGE", digest)
    monkeypatch.setattr(contract, "M45_RECORDER_IMAGE", digest)
    monkeypatch.setitem(pilot.worker, "time", SimpleNamespace(**{**vars(time), "sleep": lambda _: None}))
    monkeypatch.setattr(app_mcu_session.os, "getppid", os.getpid)
    monkeypatch.setitem(pilot.worker, "LC001_UART", str(pilot.port))
    monkeypatch.setitem(pilot.worker, "watch_attendance", lambda *_: None)
    run = pilot.worker["run"]
    pilot.fault = fault
    root = pilot.root / "control"

    def dispatch(command, **kw):
        if "tools.qualification.app_mcu_session" not in command:
            return run(command, **kw)
        assert kw["owned_group"] and "LABCRAFT_DFU_PERMIT" not in kw["env"]
        with closing(sqlite3.connect(root / "sessions.sqlite")) as db:
            permit = app_mcu_session.Permit(db, key, kw["env"]["LABCRAFT_APP_MCU_PERMIT"])
            assert permit.binding["action"] == action
            if fault == "revoke":
                app_mcu_session.hil.hil_request_close(root, key)
                with pytest.raises(ValueError):
                    permit.write(lambda: pytest.fail("write after revoke"))
                return subprocess.CompletedProcess(command, 2, "", "revoked")
            with redirect_stdout(io.StringIO()):
                events = exercise(tmp_path, action, permit=permit)
            observed = dict(status="passed", suite=report.SUITE, session=key, binding=permit.binding,
                            events=events, host_checks=report.analyze(events, action))
            if fault == "bad_trace":
                observed["events"] = []
            path = Path(permit.binding["folder"]) / (action + ".json")
            path.write_bytes(app_mcu_report.evidence_bytes(observed))
            return subprocess.CompletedProcess(command, 0, "", "")

    monkeypatch.setitem(pilot.worker, "run", dispatch)
    expiry = (datetime.now(timezone.utc) + timedelta(minutes=40)).isoformat()
    code, _, receipt = pilot.attempt("--action", action, "--bench-mode", "--execute",
        "--candidate-commit", pilot.commit, "--pilot-machine-uuid", pilot.uuid, "--pilot-expires-utc", expiry,
        "--" + action + "-id", key, "--attended-confirmation", contract.APP_PRESSURE[action])
    assert "remote_roundtrip" in receipt, receipt.get("failure")
    remote = receipt["remote_roundtrip"]
    probe = remote[action.replace("-", "_")]
    assert (code == 0) == (fault is None), probe.get("error")
    assert probe["status"] == ("passed" if fault is None else "failed")
    assert pilot.dispatched == [pilot.corrected, pilot.release]
    assert remote["final_evidence_verified"] and remote["final_firmware_role"] == "released"
    assert contract.requires_windows_heartbeat(pilot.last_request)
    for changes in (dict(development_artifact_sha256="0" * 64), dict(pressure_trains=2),
                    dict(attended_confirmation=contract.ATTENDED_2104), dict(app_mcu_id=key)):
        with pytest.raises(ValueError):
            pilot.worker["session_grant"](dict(pilot.last_request, **changes))
