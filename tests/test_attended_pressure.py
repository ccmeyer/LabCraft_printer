import ast
from collections import deque
from contextlib import redirect_stdout
from datetime import datetime, timedelta, timezone
import base64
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


def test_open_air_setup_matches_app_home_and_pauses_before_restoring_targets():
    root = Path(__file__).resolve().parents[1]
    machine = ast.parse((root / "FreeRTOS-interface/Machine_FreeRTOS.py").read_text(encoding="utf-8"))
    settings = [tuple(ast.literal_eval(a) for a in call.args[1:4])
                for call in ast.walk(machine) if isinstance(call, ast.Call) and call.args
                and isinstance(call.args[0], ast.Constant) and call.args[0].value == "HOME_PR_BOTH"]
    assert settings == [(10000, 1000, 1000)] * 3  # normal, recovery, regulators only
    header = (root / "firmware/Core/Inc/OpenAirPressure.h").read_text(encoding="utf-8")
    source = (root / "firmware/Core/Src/Diagnostics.cpp").read_text(encoding="utf-8")
    for key, value in zip(("fastHz", "slowHz", "backoffSteps"), settings[0]):
        assert f"{key} = {value}u;" in header
        assert f"openAirCadence ? OpenAirPressure::{key}" in source
    assert source.count("homeFastHz, homeSlowHz, homeBackoff,") == 2
    trace = source.split("auto runPressureTraceCase =", 1)[1].split("auto runDualPressureTrace =", 1)[0]
    assert "if (!openAirCadence) reg.start();" in trace
    assert "OpenAirPressure::prepare(" in trace
    assert trace.index("if (openAirCadence) pauseChannels();") < trace.index("reg.setTargetSafe(baselineTarget)")
    assert trace.index("if (openAirCadence) pauseChannels();") < trace.index("secondaryReg->setTargetSafe(secondaryBaselineTarget)")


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

    def regulator_home(self, home):
        summary = dict(channels=2, home_ms=11009)
        for ch, name in enumerate(("p", "r")):
            failed = self.fault in (f"{name}-home", "both-home")
            rejected = failed and ch == 0
            phase = ("release" if rejected else "probe") if failed else "backoff"
            why = ("start_rejected" if rejected else "switch_missing") if failed else "ok"
            summary.update({f"{name}_ok": int(not failed), f"{name}_phase": phase, f"{name}_why": why})
            metrics = dict(kind="progress", stage="reg_home", ch=ch, ok=int(not failed),
                           phase=phase, why=why, ms=11009 if failed else 320,
                           sw0=int(rejected), sw1=int(rejected), on=0 if failed else 2,
                           off=0 if failed else 2, seen=int(not failed), tries=1 if rejected else 4,
                           starts=0 if rejected else 4, last=6 if rejected else 0, en=int(not rejected),
                           tmr=int(not rejected), edges=0 if rejected else 65000 if failed else 1600)
            self.row(dict(test_id=0, name="selftest_progress", metrics=metrics, **{"pass": True}))
        return dict(home, metrics=summary, **{"pass": bool(summary["p_ok"] and summary["r_ok"])})

    def regulator_setup(self, ms):
        for ch in (1, 0):
            rejected = self.fault == "drive-fault" and ch == 1 and ms > 0
            moving = ch == 1 and ms > 0 and not rejected
            metrics = dict(kind="progress", stage="reg_setup", ch=ch, ms=ms,
                           raw=2075 if not self.fault and moving else 1639, fresh=1,
                           target=2075 if ch else 1638, ctl=2075 if ch else 1638,
                           hz=2000 if ch and ms else 0, dir=ch,
                           start=(6 if rejected else 0) if ch and ms else 255,
                           tries=int(bool(ch and ms)), edges=ms*2 if moving else 0,
                           busy=int(moving), tmr=int(moving), en=1, home=0, inner=0,
                           homing=0, fault=int(rejected))
            self.row(dict(test_id=0, name="selftest_progress", metrics=metrics, **{"pass": True}))

    def write(self, data):
        u = self.uart
        cmd, seq = data[2:4]
        fields = u.parse_tlvs(data[4:-2])
        number = int.from_bytes(fields[u.TAG_SEQ32], "little")
        if cmd == u.CMD_HELLO:
            self.frames.append(_hello_ack(u, u.SELFTEST_TRANSPORT_CAPS))
        elif cmd == u.CMD_SELFTEST_START:
            self.run = int.from_bytes(fields[u.TAG_RUN_ID], "little")
            assert int.from_bytes(fields[u.TAG_P3], "little") == self.scope.selector and fields[u.TAG_P2] == bytes([0])
            full = bool(fields[u.TAG_P1][0])
            self.starts.append("FULL" if full else "SAFE")
            self.frames.append(_queue_ack(u, seq, number, u.ACK_RESULT_ACCEPTED))
            self.row(self.rows[0])
            boot = self.rows[1]
            if full and self.fault == "boot":
                boot = dict(boot, metrics={"boot": 999})
            self.row(boot)
            if full:
                if getattr(self.scope, "six", False) and self.fault != "no-checkout":
                    metrics = dict(kind="progress", stage="uart6_ready", ms=832, tx=156, irq=18322,
                                   cycles=12345678, **dict.fromkeys(attended.SIX_AXES, 0xfe04))
                    if self.fault == "cross-write":
                        metrics["r"] += 1
                    for _ in range(2 if self.fault == "duplicate" else 1):
                        self.row(dict(test_id=0, name="selftest_progress", metrics=metrics, **{"pass": True}))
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
                if self.scope.selector in (2740, 2750, attended.Socket6YFreeSession.selector):
                    self.progress("socket6_motor")
                else:
                    self.progress("valve_char_reg_home" if stage == "home" else "trace_wait_ready")
            elif self.fault != "uart-loss" and self.resumes == 3:
                rows = self.rows
                if self.scope is attended.SixPressureSession:
                    home = self.regulator_home(rows[2])
                    if not home["pass"]:
                        self.row(home)
                        self.frames.append(_selftest_done(u, self.run, 3, 2, 1))
                        return len(data)
                    rows = [*rows[:2], home, *rows[3:]]
                if self.scope is attended.SixPressureSession and self.fault in ("refuel-setup", "drive-fault"):
                    rejected = self.fault == "drive-fault"
                    self.row(rows[2])
                    for ms in ([0, 6] if rejected else range(0, 15001, 500)):
                        self.regulator_setup(ms)
                    self.row(dict(rows[3], metrics=dict(idle=1, count=0, complete=0, ready_miss=0,
                                  slip=0, p_setup=0, r_setup=6 if rejected else 15026,
                                  limit="drive_fault" if rejected else "refuel_setup"), **{"pass": False}))
                    self.frames.append(_selftest_done(u, self.run, 4, 3, 1))
                    return len(data)
                for row in rows[2:]:
                    self.row(row)
                    if self.scope is attended.SixPressureSession and row["test_id"] == 2148 and not self.fault:
                        self.regulator_setup(0)
                        self.regulator_setup(1358)
                if self.scope is attended.SixPressureSession and self.fault != "no-idle":
                    self.progress("uart6_idle")
                passed = sum(row["pass"] for row in rows)
                self.frames.append(_selftest_done(u, self.run, len(rows), passed, len(rows) - passed))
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
@pytest.mark.parametrize("motion", [False, True, "socket6", "sweep", "diag"], ids=["pressure2104", "motion2002", "socket6", "sweep", "diag"])
def test_attended_dispatch_to_release(pilot, bench, cadence_report, monkeypatch, fault, motion):
    check_attended_run(pilot, bench, cadence_report, monkeypatch, fault, motion)


@pytest.mark.parametrize("fault", ["deny-fixture", "deny-recovery", "wrong-phase"])
def test_unloaded_motor_failure_paths(pilot, bench, cadence_report, monkeypatch, fault):
    check_attended_run(pilot, bench, cadence_report, monkeypatch, fault, "socket6")


@pytest.mark.parametrize("fault", ["deny-fixture", "deny-recovery", "wrong-phase", "stale-sample", "out-of-range",
                                   "wrong-speed", "duplicate-row", "still", "missing-sample", "failed-restore"])
def test_sweep_evidence_and_power_gates(pilot, bench, cadence_report, monkeypatch, fault):
    check_attended_run(pilot, bench, cadence_report, monkeypatch, fault, "sweep")


@pytest.mark.parametrize("fault", ["deny-fixture", "deny-recovery", "control-edge", "missed-edge", "early",
                                   "late", "extra-pulse", "slow-cut", "lost-latch", "wrong-speed", "bad-sg",
                                   "driver-fault", "failed-restore", "missing-row", "missing-counts", "bad-baseline", "bad-final",
                                   "line_low", "wait_timeout", "motion_done"])
def test_diag_stop_evidence_and_power_gates(pilot, bench, cadence_report, monkeypatch, fault):
    check_attended_run(pilot, bench, cadence_report, monkeypatch, fault, "diag")


@pytest.mark.parametrize("fault", [None, "probe", "boot", "deny-fixture", "same-direction", "wrong-phase",
                                   "missing-sample", "revoke-home", "failed-restore", "deny-recovery", "old-report",
                                   "wrong-speed", "cross-phase", "bad-sg", "stale-sample", "wrong-budget", "overlap-time",
                                   "stall", "carriage-only", "no-start", "cut-power", "contact-time", "travel-time", "missed",
                                   "negative-phase", "uncertain-contact", "cut-contact"])
def test_installed_y_sweep(pilot, bench, cadence_report, monkeypatch, fault):
    check_attended_run(pilot, bench, cadence_report, monkeypatch, fault, "y")


def diag_rows(fault):
    def row(test_id, name, **metrics):
        return dict(test_id=test_id, name=name, metrics=metrics, **{"pass": True})
    common = dict(sg=160, drv=1 << 30, tstep=376, arm=1000, off=1)
    control = row(2741, "socket6_diag_leg", **common, thr=32, n=4000, held=4000, edges=0, at=0, cycles=0, latch=0)
    trip = row(2742, "socket6_diag_leg", **common, thr=96, n=1050, held=1050, edges=1, at=1050, cycles=86, latch=1)
    finish = row(2740, "socket6_diag_stop", stage="restore", restore=1, thresholds=1, off=1, irq=1, uart="ok", op=0,
                 ic=254, base=2, end=11)
    if fault in ("line_low", "wait_timeout", "motion_done"):
        trip["pass"] = finish["pass"] = False
        trip["metrics"].update(arm=0, at=0, n=910, held=0, edges=0, latch=0, cycles=0, sg=0, tstep=0, off=0)
        finish["metrics"] = dict(stage="sensitive", uart=fault, phase="hold", op=18,
                                 timer="step_timing" if fault == "motion_done" else "none",
                                 dt=58000 if fault == "motion_done" else 0, off=1, ic=12, base=16, end=24)
    if fault == "missing-counts":
        for field in ("ic", "base", "end"):
            del finish["metrics"][field]
    failures = {"control-edge": (control, dict(edges=1)), "missed-edge": (trip, dict(edges=0)),
                "early": (trip, dict(at=999, n=999, held=999)), "late": (trip, dict(at=1201, n=1201, held=1201)),
                "extra-pulse": (trip, dict(held=1051)), "slow-cut": (trip, dict(cycles=45001)),
                "lost-latch": (trip, dict(latch=0)), "wrong-speed": (trip, dict(tstep=760)),
                "bad-baseline": (finish, dict(base=3)), "bad-final": (finish, dict(end=10)),
                "bad-sg": (trip, dict(sg=220)), "driver-fault": (trip, dict(drv=0x40000008)),
                "failed-restore": (finish, dict(thresholds=0))}
    if fault in failures:
        target, change = failures[fault]
        target["metrics"].update(change)
    return [control, finish] if fault == "missing-row" else [control, trip, finish]


def sweep_rows(fault, paired=False):
    rows = []
    phase = 8
    def add(test_id, name, **metrics):
        rows.append(dict(test_id=test_id, name=name, metrics=metrics, **{"pass": True}))
    selector = 2750 if paired else 2710
    rates = (500, 500, 1000, 1000, 2000, 2000) if paired else (500, 1000, 2000)
    for leg, hz in enumerate(rates):
        for i in range(8):
            pos = hz * (2 + i) // 5
            add(selector + 1 + leg * 8 + i, "socket6_sg_sample", hz=hz, i=i, p0=pos, p1=pos + hz // 10,
                sg=i * 20, tstep=12_000_000 // (hz * 16), drv=0x40100000)
        end = (phase + hz * 2 * 16 * (-1 if paired and leg % 2 else 1)) % 1024
        add((2799 if paired else 2735) + leg, "socket6_sg_plateau", hz=hz, n=hz * 2, samples=8, m0=phase, m1=end, stage="ok")
        if paired:
            rows[-1]["metrics"]["dir"] = leg % 2
        phase = end
    add(selector, "socket6_y_sweep" if paired else "socket6_sg_sweep", stage="restore", legs=len(rates), restore=1, off=1, irq=1, uart="ok", op=0)
    if fault == "same-direction":
        rows[17]["metrics"]["dir"] = 0
    elif fault == "missing-sample":
        del rows[1]
    elif fault == "duplicate-row":
        rows[1] = rows[0]
    elif fault == "stale-sample":
        rows[1]["metrics"]["p0"] = rows[0]["metrics"]["p1"]
    elif fault == "wrong-phase":
        rows[8]["metrics"]["m1"] ^= 1
    elif fault == "out-of-range":
        rows[0]["metrics"]["sg"] = 512
    elif fault == "wrong-speed":
        rows[0]["metrics"]["tstep"] = 0xfffff
    elif fault == "still":
        rows[0]["metrics"]["drv"] |= 1 << 31
    elif fault == "failed-restore":
        rows[-1]["metrics"]["restore"] = 0
    return rows


@pytest.mark.parametrize("fault", [None, "stall", "no-start", "missed", "deny-fixture", "cut-contact", "deny-recovery"])
def test_installed_y_start_in_contact(pilot, bench, cadence_report, monkeypatch, fault):
    check_attended_run(pilot, bench, cadence_report, monkeypatch, fault, "y-contact")


@pytest.mark.parametrize("fault", [None, "wrong-echo", "uncertain", "false-free", "probe", "deny-recovery", "decline-second", "boot-second"])
def test_y_threshold_search_roundtrip(pilot, bench, cadence_report, monkeypatch, fault):
    check_attended_run(pilot, bench, cadence_report, monkeypatch, fault, "y-search")


@pytest.mark.parametrize("fault", [None, "decline-pad", "boot-second", "uncertain"])
def test_y_repeat_roundtrip(pilot, bench, cadence_report, monkeypatch, fault):
    check_attended_run(pilot, bench, cadence_report, monkeypatch, fault, "y-repeat")


def loaded_rows(fault):
    if fault == "old-report":
        return sweep_rows(None, paired=True)
    rows = []
    def add(test_id, name, **metrics):
        rows.append(dict(test_id=test_id, name=name, metrics=metrics, **{"pass": True}))
    for i, pos in enumerate((100, 450, 770, 850, 930, 1010, 1090, 1170, 1250, 1330, 1410, 1490, 1570, 1650, 1730, 1810, 1890)):
        add(2751+i, "socket6_y_load_sample", i=i, phase=1, p0=pos, p1=pos+70,
            t0=(pos-1)*90000+4500000, dt=6300000, ref=6300000, sg=176 - i*8)
    add(2799, "socket6_y_move", dir=0, n=2000, peak=2000, ramp=25, m0=4, m1=644,
        win=100800000, dt=184500000, drv=0x40100000, stage="ok")
    add(2750, "socket6_y_foam", stage="restore", legs=1, restore=1, off=1, irq=1, uart="ok", op=0)
    faults = {"same-direction": (-2, dict(dir=1)), "wrong-phase": (-2, dict(m1=1)),
              "wrong-speed": (0, dict(dt=12345)), "cross-phase": (-3, dict(p1=1975)),
              "stale-sample": (0, dict(p1=40)), "bad-sg": (0, dict(sg=511)),
              "wrong-budget": (-2, dict(n=1000)), "failed-restore": (-1, dict(restore=0)),
              "overlap-time": (2, dict(t0=5)), "contact-time": (-2, dict(win=108000000)),
              "travel-time": (-2, dict(dt=201600000)), "negative-phase": (-2, dict(m1=388)),
              "stall": (-3, dict(sg=0)), "carriage-only": (-3, dict(sg=0))}
    if fault in faults:
        i, changes = faults[fault]
        rows[i]["metrics"].update(changes)
    if fault == "missing-sample":
        del rows[0]
    if fault in ("cut-power", "cut-contact"):
        kept = 3 if fault == "cut-power" else 15
        rows = rows[:kept] + rows[-2:]
        rows[-2]["metrics"].update(n=850 if fault == "cut-power" else 1820, stage="fixture")
        rows[-2]["pass"] = rows[-1]["pass"] = False
    return rows


@pytest.mark.parametrize("fault", [None, "false-diag", "wrong-dir", "bad-speed", "observe-denied", "probe",
                                   "deny-fixture", "deny-recovery", "revoke-home", "uart-loss"])
def test_y_free_roundtrip(pilot, bench, cadence_report, monkeypatch, fault):
    check_attended_run(pilot, bench, cadence_report, monkeypatch, fault, "y-free")


def free_rows(fault):
    rows = []
    phase = 256
    for i in range(16):
        short = i % 4 < 2
        edges, peak, cycles = (720, 7589, 32670648) if short else (4800, 19595, 84613368)
        tripped = fault == "false-diag" and i == 3
        final = (phase + 8 * edges * (-1 if i % 2 else 1)) % 1024
        m = dict(i=i, dir=(i % 2) ^ int(fault == "wrong-dir" and i == 1), n=200 if tripped else edges,
                 peak=peak, dt=cycles*2 if fault == "bad-speed" else cycles, ref=cycles, ts=240,
                 drv=0x40000000, m0=phase, m1=final, irq=int(tripped), stage="diag" if tripped else "ok")
        rows.append({"test_id": 2751+i, "name": "socket6_y_free_leg", "pass": not tripped, "metrics": m})
        phase = final
        if tripped:
            break
    passed = fault != "false-diag"
    rows.append({"test_id": 2750, "name": "socket6_y_free", "pass": passed,
                 "metrics": dict(stage="restore" if passed else "free_move", legs=len(rows), thr=20, cool=1000,
                                 neutral=1, restore=1, off=1, irq=1, uart="ok", op=0)})
    return rows


@pytest.mark.parametrize("fault", [None, "cross-write", "no-checkout", "duplicate", "no-idle",
                                   "deny-fixture", "deny-recovery", "boot", "revoke-home", "revoke-pressure",
                                   "expire-home", "expire-pressure", "uart-loss", "silent-fixture", "silent-recovery",
                                   "refuel-setup", "drive-fault", "p-home", "r-home", "both-home"])
def test_six_regulators(pilot, bench, cadence_report, monkeypatch, fault):
    check_attended_run(pilot, bench, cadence_report, monkeypatch, fault, False, six=True)


def test_only_bound_six_driver_pressure_uses_the_observer_transport(pilot):
    session = str(uuid4())
    request = dict(action="attended-2104", bench_mode=True, windows_transaction_id=session,
                   attended_2104_id=session, attended_confirmation=contract.SIX_PRESSURE,
                   development_artifact_sha256=contract.SIX_DRIVER_IMAGE)
    for requires in (contract.requires_windows_heartbeat, pilot.worker["requires_windows_heartbeat"]):
        assert not requires(request)
        for change in (dict(attended_confirmation=contract.ATTENDED_2104),
                       dict(development_artifact_sha256="0" * 64), dict(bench_mode=False),
                       dict(attended_2104_id=None), dict(windows_transaction_id=str(uuid4())),
                       dict(app_mcu_id=session), dict(production_service_id=session), dict(action="attended-2002")):
            assert requires(dict(request, **change))


@pytest.mark.parametrize("fault", [None, "r-home"])
def test_six_driver_lost_reply_recovers_original_verdict(pilot, bench, cadence_report, monkeypatch, fault):
    calls = []
    def lose_reply(*, request, **kwargs):
        calls.append(request["action"])
        if request["action"] == "session-status":
            original = pilot.last_request
            session = original["windows_transaction_id"]
            assert request == {"action": "session-status", "windows_transaction_id": session}
            receipt = control.hil_lookup(pilot.root / "control", session)
            # The simulated Pi translates checkout paths into its temporary root.
            assert receipt["request_digest"] == control.hil_digest(pilot.worker["session_grant"](original))
            return dict(receipt, request_digest=grant[0])
        assert calls == ["attended-2104"]
        grant.append(control.hil_digest(contract.candidate_grant(request, 1)))
        pilot.dispatch(request=request)
        raise firmware.FirmwareTransportError("lost pressure observer reply")

    grant = []
    monkeypatch.setattr(firmware, "run_remote_roundtrip", lose_reply)
    check_attended_run(pilot, bench, cadence_report, monkeypatch, fault, False, six=True)
    assert calls == ["attended-2104", "session-status"]


def check_attended_run(pilot, bench, cadence_report, monkeypatch, fault, motion, six=False):
    scope = attended.MotionSession if motion else attended.PressureSession
    action = "attended-2002" if motion else "attended-2104"
    confirmation = contract.ATTENDED_2002 if motion else contract.ATTENDED_2104
    sweep = motion == "sweep"
    diag = motion == "diag"
    contact = motion == "y-contact"
    repeat = motion == "y-repeat"
    search = repeat or motion == "y-search"
    free = motion == "y-free"
    paired = motion == "y" or contact or search or free
    motor6 = motion == "socket6" or sweep or diag or paired
    fixture_gate = "socket6-sweep-fixture" if sweep else "socket6-fixture"
    if diag:
        fixture_gate = "socket6-diag-fixture"
    if paired:
        fixture_gate = "socket6-y-contact-fixture" if contact else "socket6-y-fixture"
    gates = []
    if motor6 or six:
        import hashlib
        from tools import service_motion
        scope = attended.Socket6SweepSession if sweep else attended.Socket6MotorSession
        action = "attended-socket6"
        confirmation = contract.SOCKET6_SWEEP_CONFIRMATION if sweep else contract.SOCKET6_MOTOR_CONFIRMATION
        digest = hashlib.sha256(pilot.corrected).hexdigest()
        binding = "SOCKET6_SWEEP_IMAGE" if sweep else "SOCKET6_MOTOR_IMAGE"
        if diag:
            scope, binding = attended.Socket6DiagSession, "SOCKET6_DIAG_IMAGE"
            confirmation = contract.SOCKET6_DIAG_CONFIRMATION
        if paired:
            scope, binding = attended.Socket6YSession, "SOCKET6_Y_IMAGE"
            confirmation = contract.SOCKET6_Y_CONTACT_CONFIRMATION if contact else contract.SOCKET6_Y_CONFIRMATION
        if search:
            scope, binding = attended.Socket6YSearchSession, "SOCKET6_Y_SEARCH_IMAGE"
            confirmation = contract.SOCKET6_Y_REPEAT_CONFIRMATION if repeat else contract.SOCKET6_Y_SEARCH_CONFIRMATION
            fixture_gate = service_motion.SEARCH_FIXTURE
        if free:
            scope, binding = attended.Socket6YFreeSession, "SOCKET6_Y_FREE_IMAGE"
            confirmation = contract.SOCKET6_Y_FREE_CONFIRMATION
            fixture_gate = service_motion.Y_FREE_READY
        if six:
            action, scope, binding = "attended-2104", attended.SixPressureSession, "SIX_DRIVER_IMAGE"
            confirmation, fixture_gate = contract.SIX_PRESSURE, "six-pressure"
        monkeypatch.setattr(contract, binding, digest)
        monkeypatch.setitem(pilot.worker, binding, digest)
        monkeypatch.setitem(sys.modules, "service_motion", service_motion)
        real_open = service_motion.open_gate
        def operator(db, session, run, stage, limit):
            real_open(db, session, run, stage, limit)
            nonce, = db.execute("SELECT nonce FROM motion_2019_gates WHERE session=? AND stage=?", (session, stage)).fetchone()
            gates.append(stage)
            if six and (fault, stage) in {("silent-fixture", "six-pressure"), ("silent-recovery", "six-recovery")}:
                assert limit == 120 and service_motion.gate_status(db, session, stage) == "pending"
                offset[0] += limit + 1
                assert service_motion.gate_status(db, session, stage) == "expired"
                return
            accepted = (fault, stage) not in {("deny-fixture", fixture_gate), ("deny-recovery", "socket6-recovery"), ("deny-recovery", "six-recovery")}
            if stage == service_motion.Y_FREE_RETURN and fault == "observe-denied":
                accepted = False
            if paired and stage == service_motion.Y_FOAM_OBSERVE:
                accepted = {"stall": "stalled", "cut-contact": "stalled", "cut-power": "failed_start",
                            "carriage-only": "carriage_stopped", "missed": "missed", "no-start": "failed_start",
                            "uncertain-contact": False}.get(fault, True)
            if stage in service_motion.MARK_ANSWERS:
                accepted = False if stage == "y-mark-contact" and fault == "decline-pad" else service_motion.MARK_ANSWERS[stage]
            trial = service_motion.y_search.parse_gate(stage)
            if trial and trial.number == 2 and stage.endswith("-ready") and fault == "decline-second":
                accepted = False
            if trial and stage.endswith("-observe"):
                if repeat and trial.number == 1 and fault is None:
                    with pytest.raises(ValueError, match="Invalid operator answer"):
                        service_motion.answer_gate(db, session, run, stage, nonce, "did_not_reach_or_stall")
                    assert service_motion.gate_status(db, session, stage) == "pending"
                if fault == "uncertain":
                    accepted = "uncertain"
                elif trial.fixture == "free":
                    accepted = "stopped_before_pad" if fault == "false-free" else "free_move_completed"
                else:
                    accepted = "stopped_at_pad" if trial.threshold >= 18 else "skipped_at_pad"
            service_motion.answer_gate(db, session, run, stage, nonce, accepted)
        monkeypatch.setattr(service_motion, "open_gate", operator)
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
    if diag:
        rows = rows[:2] + diag_rows(fault)
    elif free:
        rows = rows[:2] + free_rows(fault)
    elif paired:
        rows = rows[:2] + loaded_rows(fault)
    elif sweep:
        rows = rows[:2] + sweep_rows(fault)
    elif motor6:
        rows = rows[:2] + [dict(test_id=2196, name="socket6_unloaded_motor",
            metrics=dict(stage="restore", n0=800, n1=800, m0=16, m1=528, m2=17 if fault == "wrong-phase" else 16, off=1, restore=1, irq=1), **{"pass": True})]
    elif motion:
        rows = rows[:2] + [dict(test_id=2002, name="motion_absolute_move_bounds_full",
            metrics=dict(home=3, legs=3, normal=5, inject=2, recover=2, ep=7, stop=7, t0=2100, t1=2090, t2=2180), **{"pass": True})]
    rows[0]["metrics"].update(build_epoch=stamp, **{scope.capability: 1})
    if six:
        rows[0]["metrics"].update(uart6=1, sg_xyz=1, service_2019=1)
    rows[1]["metrics"]["boot"] = 1
    port = PressurePort(rows, fault, stop, scope)
    monkeypatch.setattr(attended.uart.serial, "Serial", lambda *a, **k: port)
    monkeypatch.setattr(attended.hil, "hil_clock", lambda: time.monotonic() + offset[0])
    monkeypatch.setattr(attended.hil, "hil_boot_id", lambda: "test-boot")
    monkeypatch.setattr(attended.hil, "hil_control_root", lambda: root)
    monkeypatch.setattr(attended.os, "getppid", os.getpid)
    monkeypatch.setitem(pilot.worker, "LC001_UART", str(pilot.port))
    def watch_attendance(*_):
        if six:
            pytest.fail("Six-driver 2104 started a Windows heartbeat monitor")
    monkeypatch.setitem(pilot.worker, "watch_attendance", watch_attendance)
    previous = pilot.worker["run"]
    def worker_run(command, **kwargs):
        if any(str(part).endswith("attended_pressure.py") for part in command):
            assert command[:3] == ["/usr/bin/setpriv", "--no-new-privs", "--"]
            assert "LABCRAFT_DFU_PERMIT" not in kwargs["env"]
            monkeypatch.setenv(scope.permit_env, kwargs["env"][scope.permit_env])
            if search:
                trial = service_motion.y_search.parse_gate(gates[-1])
                assert trial is not None and gates[-1] == trial.gate("ready")
                port.scope = SimpleNamespace(selector=trial.selector, probe_name=scope.probe_name, ready_stage=scope.ready_stage)
                trip = trial.threshold >= 18 and (trial.fixture == "contact" or fault == "false-free")
                edges = 1500 if trip else 3000
                metrics = dict(i=trial.number, thr=trial.threshold + int(fault == "wrong-echo"), arm=320,
                               tstep=750, sg=82, drv=0x40000000, n=edges, held=edges, at=edges if trip else 0,
                               irq=int(trip), cut=380 if trip else 0, off=1, neutral=1)
                port.rows = [*rows[:2], dict(test_id=2799, name="socket6_y_search_move", metrics=metrics, **{"pass": True}),
                             dict(test_id=2750, name="socket6_y_search", metrics=dict(stage="restore", legs=1, restore=1,
                                  off=1, irq=1, uart="ok", op=0), **{"pass": True})]
                if fault == "boot-second" and trial.number == 2:
                    port.rows[1] = dict(port.rows[1], metrics={"boot": 2})
                port.resumes = 0
            try:
                with redirect_stdout(io.StringIO()):
                    if six:
                        assert command[-1] == "six-2104"
                    code = attended.collect(key, Path(command[-2] if motion or six else command[-1]), scope)
                    if motion:
                        assert command[-1] == ("socket6-free" if free else "socket6-search" if search else "socket6-y" if paired else "socket6-diag" if diag else "socket6-sweep" if sweep else "motion-socket6" if motor6 else "motion-2002")
            except (ValueError, OSError) as exc:
                return subprocess.CompletedProcess(command, 1, "", str(exc))
            return subprocess.CompletedProcess(command, code, "", "")
        if motor6 and "bash" in command and Path(command[command.index("--report")+1]).parent.name == "released-restore":
            assert gates[0] == fixture_gate and gates[-1] == "socket6-recovery" and fault != "deny-recovery"
            if not paired:
                assert gates == [fixture_gate, "socket6-recovery"]
        result = previous(command, **kwargs)
        if "bash" in command:
            out = Path(command[command.index("--report") + 1])
            if out.parent.name == "candidate-1":
                raw = json.loads(out.read_bytes())
                row = next(r for r in raw["results"] if r["test_id"] == 1006)
                row["metrics"][scope.capability] = 1
                if six:
                    row["metrics"].update(uart6=1, sg_xyz=1, service_2019=1)
                out.write_text(json.dumps(raw))
        return result
    monkeypatch.setitem(pilot.worker, "run", worker_run)
    expiry = (datetime.now(timezone.utc) + timedelta(minutes=40)).isoformat()
    code, original, report = pilot.attempt("--action", action, "--candidate-commit", pilot.commit,
        f"--{action}-id", key, "--attended-confirmation", confirmation, *(["--socket6-y-sweep"] if paired else ["--socket6-diag-stop"] if diag else ["--socket6-sweep"] if sweep else []),
        *(["--socket6-y-start-in-contact"] if contact else []), *(["--socket6-y-threshold-search"] if search else []),
        *(["--socket6-y-repeat"] if repeat else []),
        *(["--socket6-y-free"] if free else []),
        "--pilot-machine-uuid", pilot.uuid, "--execute", "--bench-mode", "--pilot-expires-utc", expiry)
    remote = report["remote_roundtrip"]
    passed = fault in (None, "stall", "carriage-only", "negative-phase") or (fault == "missed" and not contact)
    diagnosis = remote.get("socket6_y_threshold_search", {}) if search else remote.get(action.replace("-", "_"), remote)
    assert (code == 0) == passed, (diagnosis.get("error"), remote.get("error"), remote.get("failure"))
    if search:
        rows = remote["socket6_y_threshold_search"]["pulls"]
        expected_starts = ["SAFE", "FULL"] * len(rows)
        if fault in ("probe", "boot-second"):
            expected_starts.pop()
        if fault == "decline-second":
            expected_starts = ["SAFE", "FULL"]
        if fault == "decline-pad":
            expected_starts = ["SAFE", "FULL"] * 5
        assert port.starts == expected_starts
        if repeat and fault is None:
            result = remote["socket6_y_threshold_search"]
            assert result["flash_count"] == 0 and result["qualified_threshold"] is None
            assert result["search_status"] == "comparison_complete"
            assert [p["mark"]["mark"] for p in rows if "mark" in p] == ["free", "pad"]
            assert len(rows) == 20 and result["counts"]["16"] == {"contact": {"miss": 3}, "free": {"clear": 1}}
            assert result["counts"]["22"] == {"contact": {"hit": 3}, "free": {"clear": 1}}
        elif fault is None:
            result = remote["socket6_y_threshold_search"]
            assert result["qualified_threshold"] == 18 and result["flash_count"] == 0
            assert len(rows) <= 20 and [p["threshold"] for p in rows[:2]] == [24, 16]
            assert sum(p["classification"] == "clear" for p in rows) == 5
        if fault in ("uncertain", "wrong-echo", "probe"):
            assert len(rows) == 1
        if fault == "false-free":
            assert rows[-1]["classification"] == "early" and not remote["socket6_y_threshold_search"]["qualified_threshold"]
    else:
        assert port.starts == ([] if fault in ("deny-fixture", "silent-fixture") else ["SAFE"] if fault == "probe" else ["SAFE", "FULL"]), remote
    if six:
        assert "windows_attendance" not in report and "attendance" not in remote
        assert gates == ["six-pressure", "six-recovery"]
        if fault in (None, "p-home", "r-home", "both-home", "refuel-setup", "drive-fault"):
            raw = diagnosis["pressure_report"]
            details = next(c["details"] for c in raw["host_checks"] if c["name"] == "selftest_progress_watchdog")
            p, r = details["regulator_home"]
            assert [p["ch"], r["ch"]] == [0, 1]
            assert raw["results"][2]["test_id"] == 2148
            summary = raw["results"][2]["metrics"]
            for channel, row in (("p", p), ("r", r)):
                assert row["ok"] == int(fault not in (f"{channel}-home", "both-home"))
                for key in ("ok", "phase", "why"):
                    assert summary[f"{channel}_{key}"] == row[key]
            if not p["ok"] or not r["ok"]:
                assert raw["summary"] == dict(total=3, passed=2, failed=1)
                assert raw["results"][-1]["pass"] is False and "regulator_setup" not in details
                if not p["ok"]:
                    assert (p["why"], p["last"], p["starts"], p["edges"]) == ("start_rejected", 6, 0, 0)
                if not r["ok"]:
                    assert (r["why"], r["tmr"], r["edges"], r["on"]) == ("switch_missing", 1, 65000, 0)
        if fault in ("refuel-setup", "drive-fault"):
            raw = diagnosis["pressure_report"]
            assert raw["summary"] == dict(total=4, passed=3, failed=1)
            assert raw["results"][-1]["metrics"]["limit"] == fault.replace("-", "_")
            watchdog = next(c for c in raw["host_checks"] if c["name"] == "selftest_progress_watchdog")
            samples = watchdog["details"]["regulator_setup"]
            assert len(samples) == (4 if fault == "drive-fault" else 62)
            assert [s["ch"] for s in samples] == [1, 0] * (len(samples) // 2)
            assert samples[0]["ms"] == 0
            r = samples[-2]
            assert (r["start"], r["fault"], r["edges"]) == ((6, 1, 0) if fault == "drive-fault" else (0, 0, 30000))
            assert r["tmr"] == int(fault == "refuel-setup")
            assert remote["final_firmware_role"] == "released" and remote["final_evidence_verified"]
        if fault in ("cross-write", "no-checkout", "duplicate"):
            assert port.resumes == 0 and port.aborts == 1
        if passed:
            assert diagnosis["six_driver_uart"]["ifcnt"] == dict.fromkeys(attended.SIX_AXES, [254, 4])
            raw = diagnosis["pressure_report"]
            watchdog = next(c for c in raw["host_checks"] if c["name"] == "selftest_progress_watchdog")
            samples = watchdog["details"]["regulator_setup"]
            assert [(s["ch"], s["ms"]) for s in samples] == [(1, 0), (0, 0), (1, 1358), (0, 1358)]
            assert samples[0]["start"] == 255 and samples[2]["raw"] == 2075
            assert attended.verify_six_report(raw, False) == diagnosis["six_driver_uart"]
            for name in attended.SIX_AXES:
                check = next(c for c in raw["host_checks"] if c["name"] == "six_driver_uart")
                check["details"]["metrics"][name] ^= 1
                with pytest.raises(ValueError):
                    attended.verify_six_report(raw, False)
                check["details"]["metrics"][name] ^= 1
    if fault in ("deny-recovery", "silent-recovery"):
        assert remote["final_firmware_role"] == "recovery-required" and "leave" not in bench[0]
        assert pilot.dispatched == [pilot.corrected]
        if six:
            monkeypatch.setattr(firmware, "_git_text", lambda *unused: pilot.commit)
            def blob(repo, ref):
                name = ref.split(":", 1)[1]
                if name == pilot.artifact:
                    return pilot.corrected
                return (firmware.REPO_ROOT / name).read_text(encoding="utf-8").encode("utf-8")
            monkeypatch.setattr(firmware, "_git_bytes", blob)
            recovery = ("--action", "restore-released", "--bench-mode", "--recovery-of", str(original),
                        "--pilot-expires-utc", expiry, "--execute", "--attended-confirmation")
            assert firmware.main(["--pi-host", "offline.invalid", *recovery, contract.RECOVER_2019]) == 1
            assert pilot.dispatched == [pilot.corrected]
            code, _, recovered = pilot.attempt(*recovery, contract.SIX_PRESSURE_RECOVERY)
            assert code == 0, recovered
            assert pilot.dispatched == [pilot.corrected, pilot.release]
            assert recovered["remote_roundtrip"]["final_evidence_verified"]
        return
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
    if diag:
        if fault is None:
            result = remote["socket6_diag_stop"]["motion_validation"]
            assert result["control"]["n"] == 4000 and result["trip"]["n"] == 1050
            assert result["write_counter"] == dict(initial=254, baseline=2, final=11)
        if fault in ("line_low", "wait_timeout", "motion_done"):
            report = remote["socket6_diag_stop"]["motion_report"]
            assert report["summary"] == dict(total=5, passed=3, failed=2)
            assert report["results"][-1]["metrics"] == diag_rows(fault)[-1]["metrics"]
        for changed in (dict(socket6_sweep=True), dict(socket6_diag_stop=False), dict(socket6_diag_stop=1),
                        dict(attended_confirmation=contract.SOCKET6_SWEEP_CONFIRMATION),
                        dict(development_artifact_sha256=contract.SOCKET6_SWEEP_IMAGE)):
            with pytest.raises(ValueError):
                pilot.worker["session_grant"](dict(pilot.last_request, **changed))
    if sweep:
        if fault is None:
            measured = remote["socket6_sweep"]["motion_validation"]["speeds"]
            assert [(r["minimum"], r["median"], r["maximum"]) for r in measured] == [(0, 70, 140)] * 3
            assert [len(r["samples"]) for r in measured] == [8, 8, 8]
        for changed in (dict(attended_confirmation=contract.SOCKET6_MOTOR_CONFIRMATION),
                        dict(socket6_sweep=False), dict(socket6_sweep="true"),
                        dict(development_artifact_sha256=contract.SOCKET6_MOTOR_IMAGE)):
            with pytest.raises(ValueError):
                pilot.worker["session_grant"](dict(pilot.last_request, **changed))
    if search:
        for change in (dict(socket6_y_repeat=not repeat), dict(socket6_y_repeat=1), dict(socket6_y_threshold_search=False), dict(socket6_y_start_in_contact=True),
                       dict(attended_confirmation=contract.SOCKET6_Y_CONFIRMATION), dict(development_artifact_sha256=contract.SOCKET6_Y_IMAGE)):
            with pytest.raises(ValueError):
                pilot.worker["session_grant"](dict(pilot.last_request, **change))
    elif free:
        result = remote["socket6_y_free"]
        if fault is None:
            assert gates == [fixture_gate, service_motion.Y_FREE_RETURN, "socket6-recovery"]
            assert len(result["motion_validation"]["moves"]) == 16 and result["flash_count"] == 0
        if fault == "false-diag":
            leg = result["motion_report"]["results"][-2]
            assert leg["metrics"]["i"] == 3 and leg["metrics"]["stage"] == "diag"
            assert service_motion.Y_FREE_RETURN not in gates
        for change in (dict(socket6_y_free=False), dict(socket6_y_free=1), dict(socket6_y_sweep=False),
                       dict(socket6_y_threshold_search=True), dict(socket6_y_start_in_contact=True),
                       dict(attended_confirmation=contract.SOCKET6_Y_REPEAT_CONFIRMATION),
                       dict(development_artifact_sha256=contract.SOCKET6_Y_SEARCH_IMAGE)):
            with pytest.raises(ValueError):
                pilot.worker["session_grant"](dict(pilot.last_request, **change))
    elif paired:
        pulls = remote["socket6_y_sweep"].get("pulls", [])
        if fault in (None, "stall", "carriage-only", "missed", "uncertain-contact", "no-start", "negative-phase"):
            assert gates == [fixture_gate, service_motion.Y_FOAM_OBSERVE, "socket6-recovery"]
            assert len(pulls) == 1 and pulls[0]["trial"] == ("pad at fixed frame stop" if contact else "dense foam")
            samples = pulls[0]["motion_validation"]["samples"]
            assert len(samples) == 17 and all(s["rpm"] == 18.75 for s in samples)
            assert samples[2]["commanded_end_mm"] < 10 and samples[-1]["commanded_start_mm"] > 17
            assert pulls[0]["nominal_fixture_mm"] == (dict(gap=0) if contact else dict(
                gap=10, relaxed_thickness=12, approximate_compressed_thickness=5, commanded_travel=20))
            expected = {"stall": "observed_motor_stall", "carriage-only": "carriage_loss_only", "missed": "no_contact",
                        "uncertain-contact": "uncertain_stop", "no-start": "failed_to_start"}
            assert pulls[0]["outcome"]["observation"] == expected.get(fault, "contact_with_travel")
            if fault in ("stall", "carriage-only"):
                assert samples[-1]["sg"] == 0
        if fault in ("cut-power", "cut-contact"):
            assert len(pulls) == 1 and pulls[0]["status"] == "failed"
            assert pulls[0]["outcome"]["observation"] == ("observed_motor_stall" if fault == "cut-contact" else "failed_to_start")
            kept = [r for r in pulls[0]["motion_report"]["results"] if r["name"] == "socket6_y_load_sample"]
            assert len(kept) == (15 if fault == "cut-contact" else 3)
        for change in (dict(socket6_y_sweep=False), dict(socket6_y_sweep=1), dict(socket6_sweep=True),
                       dict(socket6_y_start_in_contact=not contact), dict(socket6_y_start_in_contact=1),
                       dict(socket6_diag_stop=True), dict(attended_confirmation=contract.SOCKET6_SWEEP_CONFIRMATION),
                       dict(development_artifact_sha256="63825ec694429ff891185574fbdb49bbcf2b6dcb0d4508a183c2d9fbd461111b"),
                       dict(attended_confirmation="I authorize the attended Y free-space control and bounded cushioned pull through socket 6 with motor power initially off"),
                       dict(development_artifact_sha256="49cdd6eab45171907d97bd89370a08672d634a0dc5a73e35f5c7940dc562aa2d"),
                       dict(attended_confirmation="I authorize the attended loaded Y sled pulls through socket 6 with motor power initially off"),
                       dict(attended_confirmation="I authorize the attended no-drag Y well hop and longer move through socket 6 with motor power initially off"),
                       dict(development_artifact_sha256="3c7b27ba25456785e3294ff70428b450c7ca7ceeae43de84933c9f1bab6950ef"),
                       dict(development_artifact_sha256="e85155f8dabf1093c7f7a9f93598f7db087faadf5887bf379c4d6a57a9204a9b"),
                       dict(development_artifact_sha256=contract.SOCKET6_SWEEP_IMAGE)):
            with pytest.raises(ValueError):
                pilot.worker["session_grant"](dict(pilot.last_request, **change))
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


@pytest.mark.parametrize("contact", [False, True])
def test_foam_pull_permit_is_single_use_even_after_full_start(tmp_path, monkeypatch, contact):
    import sqlite3
    from tools import service_motion
    session = str(uuid4())
    monkeypatch.setattr(attended.hil, "hil_boot_id", lambda: "test-boot")
    monkeypatch.setattr(attended.hil, "hil_clock", time.monotonic)
    monkeypatch.setattr(attended.os, "getppid", os.getpid)
    grant = {"restore_on_close": True, "candidates": [], "max_attempts": 0}
    with control.PiHilSession.open(tmp_path, session, grant, boot="test-boot", clock=time.monotonic,
            duration=1200, reserve=600, recovery_binding={"release": ["r", "s"]}) as owner:
        def confirm(stage, run):
            service_motion.open_gate(owner.conn, session, run, stage, 120)
            nonce, = owner.conn.execute("SELECT nonce FROM motion_2019_gates WHERE session=? AND stage=?",
                                        (session, stage)).fetchone()
            service_motion.answer_gate(owner.conn, session, run, stage, nonce, True)
        def issue(run):
            return attended.issue(owner, "candidate", 3, run, socket6_y=True, y_start_in_contact=contact)
        first_gate, other_gate = service_motion.Y_FOAM_READY, service_motion.Y_CONTACT_READY
        if contact:
            first_gate, other_gate = other_gate, first_gate
        confirm(other_gate, 50)
        with pytest.raises(ValueError):
            issue(50)
        confirm(first_gate, 50)
        with pytest.raises(ValueError, match="different run"):
            issue(99)
        first = issue(50)
        with pytest.raises(sqlite3.IntegrityError):
            issue(50)
        scope = attended.Socket6YSession(owner.conn, session, first)
        scope.start(len, b"probe", 51, "SAFE")
        scope.probe_run = 51
        scope.start(len, b"pull", 52, "FULL")
        with pytest.raises(ValueError):
            scope.start(len, b"repeat", 53, "FULL")
        with pytest.raises(sqlite3.IntegrityError):
            issue(50)
        owner.finish({"status": "passed"}, verified=True)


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


def add_six_markers(cadence_report, inventory):
    for metrics, ids in ((dict(kind="progress", stage="uart6_ready", ms=800, tx=156, irq=50000,
                                cycles=2000000, **dict.fromkeys(attended.SIX_AXES, 0xfe04)), [1006, 1041]),
                         (dict(kind="progress", stage="uart6_idle"), inventory)):
        cadence_report["host_checks"].append({"name": "six_driver_uart", "pass": True,
            "details": dict(run_id=cadence_report["run_id"], prior_ids=ids, metrics=metrics)})


@pytest.mark.parametrize("six", [False, True])
def test_single_windows_command_collects_and_checks_open_air_timing(campaign, cadence_report, six):
    from tools.pressure_cadence_report import analyze
    remote = campaign.pilot["remote_roundtrip"]
    campaign.args.open_air_candidate = remote["stages"][0]["source_commit"]
    campaign.args.attended_confirmation = contract.ATTENDED_2104
    remote["stages"] = [remote["stages"][0], remote["stages"][-1]]
    cadence_report["results"][2]["metrics"]["home_ms"] = 1570
    remote["attended_2104"] = {"status": "passed", "flash_count": 0, "pressure_report": cadence_report,
        "pressure_validation": dict(analyze(cadence_report), report_sha256="sha"), "collector_evidence": {"sha256": "sha"}}
    if six:
        campaign.args.attended_confirmation = contract.SIX_PRESSURE
        remote["stages"][0]["artifact_sha256"] = contract.SIX_DRIVER_IMAGE
        cadence_report["results"][0]["metrics"].update(uart6=1, service_2019=1, attended_2104=1, sg_xyz=1)
        for stage, run, now in (("six-pressure", 51, 100), ("six-recovery", 0, 300)):
            remote["motion_fixture" if run else "motion_handoff"] = dict(
                session=campaign.args.run_id, stage=stage, run_id=run, opened=now, answered=now+1,
                deadline=now+60, nonce=uuid4().hex[:16])
        add_six_markers(cadence_report, attended.PRESSURE_IDS)
        remote["attended_2104"].update(prior_run_id=51, six_driver_uart=attended.verify_six_report(cadence_report, False))
    assert campaign.run() == 0
    assert campaign.calls == ["initial-status", "sync", "validate", "lock-check", "attended-2104", "final-status"]
    assert campaign.result()["attended_2104"]["home_ms"] == 1570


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
