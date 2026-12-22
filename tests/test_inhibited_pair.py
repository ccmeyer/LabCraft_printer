"""HIL-8D. Execute the actual Windows/Pi owner source with no physical devices."""
from contextlib import closing, redirect_stdout
from copy import deepcopy
import base64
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
from tests.fakes.gpio import fake_gpio
from tests.fakes.pressure_log import diagnostic_log
from tests.fakes.pressure_shutdown import shutdown_log
from tests.fakes.pressure_exit import capture
from tests.fakes.diagnostic_qualification import C02_DIAGNOSTICS
from tools import lc001_bench
from tools import hil_pilot_contract as local, pi_hil_session as hil
from tools.qualification import production_service as service
from tools.qualification.hil import inhibited as pair, inhibited_evidence as evidence


def release_safe(raw, boot, fault=None):
    """v1.3.1 can arm directly or via its own software recovery reset."""
    recovery = int(fault in ("release-recovery", "release-unarmed", "release-wrong-count"))
    count = 10 + 2 * recovery + int(fault == "sticky-release") - int(fault == "release-wrong-count")
    boot += int(fault != "stale-release") + recovery
    crash = next(row for row in raw["results"] if row["test_id"] == 1041)
    crash["metrics"].update(boot=boot, sticky=1, sticky_ct=count, raw_sr=3, pending=0, wdg_late="none",
                            fault="none", task="none", reset="soft" if recovery else "pin", fault_ct=0, wdg_ct=0)
    watchdog = next(row for row in raw["results"] if row["test_id"] == 1042)
    watchdog.update(name="watchdog_supervisor_safe", metrics=dict(
        enabled=int(fault != "release-unarmed"), arm_result="armed", live_n=4, req_n=4,
        recovery_boot=recovery, late_task="none", raw_sr=3 if recovery else 0, sticky_ct=recovery,
        timeout_ms=4000, init_timeout_ms=20))
    raw["startup_reset_report"] = dict(boot_count=boot, watchdog_sticky_count=count, watchdog_raw_sr=3,
        reset_seq32=raw["run_id"], reset_cause=3 if recovery else 2, reset_flags=5, recovery_boot=recovery,
        fault_count=0, watchdog_count=0, last_fault=0, last_task=0, active_command=0, watchdog_late_task=0)
    raw["host_checks"].insert(1, {"name": "selftest_start_ack", "pass": True, "details": {"run_id": raw["run_id"]}})
    raw["host_checks"].append({"name": "selftest_progress_watchdog", "pass": True,
                               "details": {"startup_reset_report": deepcopy(raw["startup_reset_report"])}})


@pytest.fixture
def rig(pilot, bench, monkeypatch, tmp_path, request):
    c01 = getattr(request, "param", None) == "c01"
    c02 = getattr(request, "param", None) == "c02"
    app = getattr(request, "param", None) in contract.APP_CASES
    scope = request.param if app else "c02" if c02 else "c01" if c01 else "inhibited_pair"
    pin_name = "INHIBITED_PARENT" if scope == "inhibited_pair" else scope.upper() + "_PARENT"
    key = str(uuid4())
    clock = [100.]
    if c01 or c02 or app:
        pilot.corrected += b"[Perf] %u begin v=5 id=%lu\0[Perf] %u exit id=%lu\0"
        pilot.images[pilot.commit] = pilot.candidate = pilot.corrected
    digest = hashlib.sha256(pilot.corrected).hexdigest()
    stamp = contract.pilot_build_stamp(pilot.corrected)
    release = hashlib.sha256(pilot.release).hexdigest()
    baseline = firmware.file_sha256(pilot.state)
    root = pilot.root / "control"
    namespace = pilot.worker
    state = SimpleNamespace(fault=None, mutate=None, key=key, calls=[], workers=[], baseline=baseline,
                            gpio=fake_gpio(1, tmp_path, monkeypatch), pulses=[], starts=[], logs=[], boot=20, ids=[], root=root)
    state.diagnostics = C02_DIAGNOSTICS if c02 else b""
    parent = "c"*40
    # A simulated bench has one parent regardless of the checkout running pytest.
    pins = dict(C01_PARENT=None, C02_PARENT=None, C03_PARENT=None, C04_PARENT=None, D12_PARENT=None, D03_PARENT=None,
                INHIBITED_PARENT=None)
    pins[pin_name] = parent
    if c01 or c02 or app:
        pins.update(C01_IMAGE=digest, C01_STAMP=stamp, EXIT_REVIEW_BUILD=(digest, stamp),
                    C02_PRIOR_BUILD=(digest, stamp),
                    INHIBITED_RELEASE_STAMP=contract.pilot_build_stamp(pilot.release))
    else:
        pins.update(INHIBITED_IMAGE=digest, INHIBITED_STAMP=stamp)
    if c01 or c02 or app:
        pins["C04_PRIOR"] = dict(contract.C04_PRIOR, state=baseline, image=digest)
        pins["C03_PRIOR"] = dict(contract.C03_PRIOR, state=baseline, image=digest)
        pins["D03_PRIOR"] = dict(contract.D03_PRIOR, state=baseline, image=digest)
        pins["D12_PRIOR"] = dict(contract.D12_PRIOR, state=baseline, image=digest)
    if c02:
        pins["C02_PRIOR"] = dict(contract.C02_PRIOR, state=baseline)
    for name, value in dict(**pins, INHIBITED_TAG_COMMIT="e"*40, INHIBITED_RELEASE=release,
                            LC001_MACHINE_UUID=pilot.uuid).items():
        monkeypatch.setattr(contract, name, value)
        monkeypatch.setattr(local, name, value)
        monkeypatch.setitem(namespace, name, value)
    original_dfu = pilot.usb.run_dfu
    state.option_commands = []

    def option_dfu(cmd, **kwargs):
        if cmd[-1] != "-l" and cmd[9:11] != ["-a", "1"]:
            return original_dfu(cmd, **kwargs)
        assert pilot.usb.stage == "candidate-1" and pilot.usb.readbacks == [pilot.release] and not pilot.downloads
        assert cmd[:9] == ["/usr/bin/dfu-util", "-d", ",0483:df11", "--path", "3-1", "-S",
                           "STM32FxSTM32", "--devnum", "16"]
        assert kwargs["timeout"] == 5 and kwargs["check"] is True
        state.option_commands.append(cmd)
        if cmd[9:] == ["-l"]:
            prefix = 'Found DFU: [0483:df11] ver=2200, devnum=16, cfg=1, intf=0, path="3-1", alt='
            suffix = '", serial="STM32FxSTM32"'
            option = prefix + '1, name="@Option Bytes  /0x1FFFC000/01*016 e' + suffix
            flash = prefix + '0, name="@Internal Flash  /0x08000000/04*016Kg,01*064Kg,03*128Kg' + suffix
            lines = [option, flash]
            if state.fault == "ambiguous-options":
                lines.append(option)
            if state.fault == "wrong-layout":
                lines[0] = option.replace("016 e", "032 e")
            if state.fault == "wrong-flash":
                lines[1] = flash.replace("03*128", "07*128")
            return subprocess.CompletedProcess(cmd, 0, "\n".join(lines))
        assert cmd[9:-1] == ["-a", "1", "-s", "0x1FFFC000:16", "-U"]
        assert not Path(cmd[-1]).exists()
        block = bytes.fromhex("edaa1255edaa1255ff7f0080ff7f0080")
        second = len(state.option_commands) == 3
        if state.fault == "option-timeout":
            raise subprocess.TimeoutExpired(cmd, 5)
        if state.fault == "option-error" and second:
            raise subprocess.CalledProcessError(1, cmd)
        if state.fault == "option-swap":
            pilot.usb.devnum += 1
        if state.fault == "option-revoke":
            hil.hil_request_close(root, key)
        if state.fault == "option-stale" and second:
            clock[0] += 3
        if state.fault == "option-drift" and second:
            block = block[:-1] + b"0"
        block = {"hardware-start": b"\xcd" + block[1:], "wrong-rdp": b"\xed\x00" + block[2:],
                 "blank": b"\xff"*16, "short": block[:-1], "oversize": block + b"0"}.get(state.fault, block)
        Path(cmd[-1]).write_bytes(block)
        return subprocess.CompletedProcess(cmd, 0)
    monkeypatch.setattr(pilot.usb, "run_dfu", option_dfu)
    original_text, original_bytes = namespace["git_text"], namespace["git_bytes"]
    def text(repo, cmd, *args):
        if cmd == "tag" and args[0] == "--points-at":
            return "release" if state.fault == "tagged" else ""
        if cmd == "rev-list":
            return f"{parent} {'a'*40}" if args[-1] == parent else f"{pilot.commit} {parent}"
        if cmd == "diff" and "--no-renames" in args:
            paths = [pilot.artifact if args[-1] == parent else "tools/hil_pilot_contract.py"]
            if state.fault == "extra-change":
                paths.append("tools/run_selftest.py")
            return "\n".join(paths)
        return original_text(repo, cmd, *args)
    def blob(repo, spec):
        if spec.endswith(":tools/hil_pilot_contract.py"):
            pin = f'"{parent}"' if spec.startswith(pilot.commit) else "None"
            return f"\n{pin_name} = {pin}\n".encode()
        return original_bytes(repo, spec)
    monkeypatch.setitem(namespace, "git_text", text)
    monkeypatch.setitem(namespace, "git_bytes", blob)
    monkeypatch.setattr(hil, "hil_clock", lambda: clock[0])
    monkeypatch.setitem(namespace, "hil_clock", hil.hil_clock)
    monkeypatch.setattr(pair, "time", SimpleNamespace(sleep=lambda delay: clock.__setitem__(0, clock[0]+delay+.001)))
    monkeypatch.setattr(os, "getppid", os.getpid)
    monkeypatch.setattr(service, "time", SimpleNamespace(monotonic=time.monotonic, sleep=lambda delay: None))
    monkeypatch.setattr(dfu_update, "_rom_devices", lambda: [])
    # Keep the application reset and its cleanup real. Only the chip is fake.
    pulse_reset = dfu_update.BootReset.pulse_reset

    def pulse(pins, low_ms):
        assert (pins.boot_chip, pins.rst_chip,
                pins.boot_offset, pins.rst_offset, pins.boot_active_high, pins.reset_active_low) == (
                    "gpiochip0", "gpiochip0", 24, 23, True, False)
        with closing(sqlite3.connect(root / "sessions.sqlite")) as db:
            assert db.execute("SELECT state FROM inhibited_work_v1 WHERE step='reset-only'").fetchone() == ("spent",)
        pulse_reset(pins, low_ms=low_ms)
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

    active = []

    def probe(cmd):
        if cmd[0] == "/usr/bin/setpriv":
            assert cmd[-1] == pair.debug.BENCH_ADAPTER
            return subprocess.CompletedProcess(cmd, 0, b"CP2102 /dev/ttyUSB0 55\n", b"")
        assert cmd == ["/usr/bin/sudo", "-n", "/usr/bin/fuser", "/dev/ttyUSB0"]
        if not active:
            denied = state.fault in ("denied-before", "changed-after") or (
                state.fault == "denied-second" and state.logs)
            error = b"Cannot stat /proc/5/fd/1: Permission denied" if denied else b""
            return subprocess.CompletedProcess(cmd, 1, b"", error)
        extra = b"  999" if state.fault == "competing-reader" else b""
        return subprocess.CompletedProcess(cmd, 0, str(active[0]).encode() + extra, b"/dev/ttyUSB0:")
    monkeypatch.setattr(pair.debug, "_probe_command", probe)

    class Reader:
        def __init__(self, command, *, cwd, stdin, stdout, stderr, start_new_session):
            assert start_new_session and "os.O_RDONLY" in command[-3] and "ssh" not in command
            assert "sudo" not in command[-3] and "fuser" not in command[-3]
            assert command[-2:] == ["1260" if scope == "d12" else "1150" if app else "1000", "CP2102 /dev/ttyUSB0 55"]
            compile(command[-3], "<reader>", "exec")
            self.returncode = None
            self.stdout = stdout
            self.stderr = stderr
            self.stdin = io.BytesIO()
            self.pid = 41 + len(state.logs)
            assert not active
            active.append(self.pid)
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
            active.clear()
            if len(state.ids) == (3 if c02 or app else 6):
                if app and state.fault not in ("v3-log", "v4-log"):
                    from tests.fakes.pressure_candidate import app_capture
                    case = "D01+D02" if scope == "d12" else scope.upper()
                    text = app_capture(case, state.events, state.ids, boot=state.boot).decode()
                    faults = {
                        "exit-boot": (f"boot={state.boot} count=1", "boot=123 count=1"),
                        "exit-active": ("count=0\n", "count=1\n"),
                        "exit-session": (f"session={state.events[0]['session']} seq=13", "session=0 seq=13"),
                        "exit-sequence": ("seq=13 ms=", "seq=9 ms="),
                        "exit-ambient": ("prior=1638", "prior=764"),
                        "exit-retirement": ("restored=2075 retired=1", "restored=2075 retired=0"),
                        "exit-travel": ("target=500 end=500", "target=500 end=501"),
                        "exit-waits": ("low=1 waits=50", "low=1 waits=49"),
                    }
                    if scope == "d03":
                        faults.update({"exit-session": (f"session={state.events[0]['session']} seq=9", "session=0 seq=9"),
                                       "exit-sequence": ("seq=9 ms=", "seq=13 ms="),
                                       "exit-ambient": ("prior=764", "prior=1638")})
                    if scope in ("c04", "d12"):
                        faults = {
                            "exit-boot": (f"boot={state.boot} count=0", "boot=123 count=0"),
                            "exit-active": ("count=0\n", "count=1\n"),
                            "missing-timer": ("done=400", "done=399"),
                            "wrong-starts": ("starts=200", "starts=199"),
                            "wrong-window": ("port=1 slot=5", "port=1 slot=4"),
                            "missing-arm": ("arm n=2 us=3,3,3", "arm n=0 us=0,0,0"),
                        }
                    if state.fault in faults:
                        old, new = faults[state.fault]
                        assert old in text
                        text = text.replace(old, new, 1)
                elif app:
                    from tests.fakes.pressure_log import app_fixture
                    from tests.fakes.pressure_shutdown import app_windows
                    raw, _ = app_fixture(state.ids, state.events, startup=scope != "c04")
                    text = app_windows(raw.encode()).decode() if state.fault != "v3-log" else raw
                elif (c01 or c02) and state.fault != "v3-log":
                    spike = state.fault in ("vent-spike", "vent-review", "reject", "reject-overlap", "reject-mismatch")
                    if state.fault != "v4-log":
                        text = capture("C02" if c02 else "C01", ids=state.ids, boot=state.boot, spike=spike).decode()
                        if state.fault == "exit-boot":
                            text = text.replace(f"boot={state.boot} count=0", "boot=123 count=0", 1)
                        if state.fault == "exit-active":
                            text = text.replace("count=0\n", "count=1\n", 1)
                        if state.fault == "missing-arm":
                            text = text.replace("arm n=2 us=3,3,3", "arm n=0 us=0,0,0")
                        if state.fault == "arm":
                            text = text.replace("arm n=0 us=0,0,0", "arm n=1 us=3,3,3", 1)
                    else:
                        text = shutdown_log(state.ids, passive=c01, spike=spike).decode()
                    if c02 and state.fault == "reject":
                        # A 301-count rebound still fails, even inside the vent window.
                        text = text.replace("2287,2022", "2323,2022")
                    if state.fault in ("reject-overlap", "reject-mismatch"):
                        # Alter one overlapping row or all copies to test
                        # consistency within the log and against the 2104 trace.
                        text = text.replace("ms=12,0,0,2", "ms=11,0,0,3", 1 if state.fault == "reject-overlap" else -1)
                    if state.fault == "wrong-window":
                        text = text.replace("port=1 slot=5", "port=1 slot=4", 1)
                else:
                    text = diagnostic_log(state.ids, passive=not c02).replace("begin v=2", "begin v=3")
                if (c01 or c02 or app) and state.fault != "reader-too-short":
                    clock[0] += 240 if scope == "d03" else 180 if scope == "d12" else 50 if app else 10
                    with closing(sqlite3.connect(root / "sessions.sqlite")) as db, db:
                        db.execute("UPDATE inhibited_contact_v1 SET contact=? WHERE session=?", (clock[0], key))
                if state.fault in ("review", "vent-review"):
                    text = text.replace("dispatch n=1 us=3,3,3", "dispatch n=1 us=3,3,13000")
                if state.fault == "truncate":
                    text = text[:-10]
                self.stdout.write(text.encode()[len(self.header):])
                self.stderr.write(state.diagnostics)
            self.returncode = 0
            return 0
    monkeypatch.setattr(pair, "subprocess", SimpleNamespace(Popen=Reader, PIPE=subprocess.PIPE,
                                                            TimeoutExpired=subprocess.TimeoutExpired))
    run = namespace["run"]
    def dispatch(command, **kw):
        if "LABCRAFT_QUALIFICATION_APP_PERMIT" in kw.get("env", {}):
            assert app and kw["owned_group"] and command[-1] == key
            assert not {"LABCRAFT_APP_MCU_PERMIT", "LABCRAFT_C02_PERMIT", "LABCRAFT_DFU_PERMIT"} & kw["env"].keys()
            return state.app_child(command, **kw)
        if "LABCRAFT_C02_PERMIT" in kw.get("env", {}):
            assert c02 and kw["owned_group"] and command[-1] == key
            assert not {"LABCRAFT_PRESSURE_PERMIT", "LABCRAFT_INHIBITED_PERMIT", "LABCRAFT_DFU_PERMIT"} & kw["env"].keys()
            return state.powered_child(command, **kw)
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
        if result.returncode:
            return result
        if "bash" in command or "-u" in command:
            filename = "--report" if "bash" in command else "--out"
            path = Path(command[command.index(filename) + 1])
            role = path.parent.name
            if role == "released-restore":
                if c01 or c02 or app:
                    raw = json.loads(path.read_bytes())
                    release_safe(raw, state.boot, state.fault)
                    path.write_text(json.dumps(raw))
                if state.fault == "release-failure":
                    result.returncode = 1
                return result
            startup = role in ("candidate-1", "inhibited-restart")
            assert kw["env"].get("LABCRAFT_PASSIVE_STARTUP") == ("1" if startup else None)
            state.starts.append(role)
            if state.fault == "proof-replaced" and role == "inhibited-item-1-witness":
                with closing(sqlite3.connect(root / "sessions.sqlite")) as db, db:
                    db.execute("UPDATE lc001_watchdog_v1 SET evidence=NULL")
            raw = json.loads(path.read_bytes())
            run_id = raw["run_id"] = 100 + len(state.starts)
            state.ids.append(run_id)
            raw["host_checks"] = [c for c in raw["host_checks"] if c["name"] != "passive_startup_status"]
            for c in raw["host_checks"]:
                c["details"]["run_id"] = run_id
            cause = "pin"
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
                                  pending=0, fault_ct=0, wdg_late="none", sticky=1, sticky_ct=10, raw_sr=3)
            recovery = int(bool(state.pulses) and state.fault == "recovery-pin")
            wd = next(r for r in raw["results"] if r["test_id"] == 1042)
            wd.update(name="watchdog_supervisor_safe", metrics=dict(enabled=1, arm_result="armed",
                      live_n=4, req_n=4, recovery_boot=recovery, late_task="none", raw_sr=0, sticky_ct=0))
            if role == "inhibited-item-1-witness" and state.fault == "watchdog-skip":
                wd["metrics"].update(arm_result="sticky_status_skip", enabled=0, live_n=0, req_n=0)
            raw["startup_reset_report"] = None
            if startup:
                raw["startup_reset_report"] = dict(boot_count=state.boot, reset_seq32=run_id,
                    reset_cause=2, reset_flags=5, watchdog_sticky_count=10, watchdog_raw_sr=3,
                    fault_count=0, watchdog_count=0, last_fault=0,
                    active_command=0, watchdog_late_task=0, recovery_boot=recovery)
                if state.pulses and state.fault == "wrong-cause":
                    raw["startup_reset_report"]["reset_cause"] = 3
                if state.pulses and state.fault == "missing-reset":
                    raw["startup_reset_report"] = None
                if not state.pulses or state.fault != "missing-idle":
                    raw["host_checks"].append(startup_check(run_id))
            if state.mutate:
                state.mutate(role, raw)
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
        action = "attended-" + scope if c02 or app else "safe-pilot"
        field, phrase = contract.ATTENDED_FIXTURES[action] if app or c02 else (
            "production_service_id", contract.C01_CONFIRMATION if c01 else contract.INHIBITED_CONFIRMATION)
        code, _, receipt = pilot.attempt("--action", action, "--bench-mode", "--execute",
            "--candidate-commit", pilot.commit, "--pilot-machine-uuid", pilot.uuid, "--pilot-expires-utc", deadline,
            "--operator", "offline operator", "--" + field.replace("_", "-"), key,
            "--attended-confirmation", phrase,
            "--app-state" if app else "--c02-state" if c02 else "--c01-state" if c01 else "--inhibited-pair-state", baseline)
        state.wrapper = receipt
        assert "remote_roundtrip" in receipt, receipt.get("failure")
        remote = receipt["remote_roundtrip"]
        state.plan = pilot.last_request[scope]["plan"]
        return code, remote
    state.execute = execute
    return state


def test_one_install_one_application_reset_and_one_verified_release(rig, pilot, bench):
    code, remote = rig.execute()
    assert code == 0, (remote.get("failure"), remote.get("production_service", {}).get("error"))
    assert rig.workers == rig.logs == ["item-1", "item-2"]
    assert rig.starts == ["candidate-1", "inhibited-item-1-witness", "inhibited-restart", "inhibited-item-2-witness"]
    assert rig.pulses == [200]
    assert [call for call in rig.gpio.calls if call[0] == "set"] == [
        ("set", 24, 0), ("set", 23, 1), ("set", 23, 0), ("set", 24, 0)]
    assert len(rig.gpio.handles) == 2 and all(h.closed for h in rig.gpio.handles)
    assert len(rig.calls) == 8 and len(pilot.downloads) == 2
    assert remote["final_evidence_verified"] and bench[0][-1] == "leave"
    assert "attended_confirmation" not in json.loads((Path(remote["session_path"]) / "request.json").read_bytes())
    verified = evidence.replay(remote, rig.plan, rig.key, remote["operator"], firmware.file_sha256(pilot.state))
    assert [row["boot"] for row in verified] == [20, 21]
    assert rig.plan["profile"] == "inhibited-pair-v3"
    assert len(rig.option_commands) == 3
    assert rig.option_commands[1][-1] != rig.option_commands[2][-1]
    assert all(not Path(cmd[-1]).exists() for cmd in rig.option_commands[1:])
    proof = remote["stages"][0]["rom_identity"]["watchdog_option"]
    assert proof["samples"] == ["edaa1255edaa1255ff7f0080ff7f0080"]*2
    assert proof["policy"] == rig.plan["watchdog_option"] and proof["wdg_sw"] == 1
    for row in verified:
        assert row["witness"]["cause"] == "pin" and row["witness"]["recovery_boot"] == 0
        assert row["witness"]["history"] == {"sticky": 1, "sticky_ct": 10, "raw_sr": 3}
    assert "token" not in json.dumps(remote["production_service"])
    with pytest.raises(RuntimeError, match="already claimed"):
        pilot.worker["firmware_session"](pilot.last_request)


@pytest.mark.parametrize("fault,items,pulses", [
    ("denied-before", 0, 0), ("denied-second", 1, 0), ("competing-reader", 0, 0),
    ("no-reader", 0, 0), ("lost-contact", 1, 0), ("pressure", 1, 0), ("truncate", 1, 0),
    ("reader-swap", 1, 0), ("review", 1, 0), ("stop-after-spend", 1, 0),
    ("gpio-request", 1, 0), ("gpio-release", 1, 1),
    ("lost-pulse", 1, 1), ("unchanged", 1, 1), ("skipped", 1, 1), ("watchdog", 1, 1),
    ("missing-idle", 1, 1), ("stale-clock", 0, 0), ("extra-soft-reset", 1, 1),
    ("reset-in-witness", 1, 0), ("changed-target", 1, 0), ("no-budget", 0, 0),
    ("worker-cleanup", 0, 0), ("release-failure", 2, 1), ("wrong-cause", 1, 1),
    ("missing-reset", 1, 1), ("watchdog-skip", 1, 0), ("recovery-pin", 1, 1), ("proof-replaced", 1, 0),
])
def test_interruptions_stop_before_next_slot(rig, pilot, bench, monkeypatch, fault, items, pulses):
    rig.fault = fault
    if fault == "gpio-request":
        rig.gpio.fail = ("request", 23)
    elif fault == "gpio-release":
        rig.gpio.fail = ("release", 24)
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
    if fault in ("stale-clock", "no-reader", "no-budget", "denied-before", "competing-reader"):
        assert not pilot.downloads and not journal["requests"]
        assert "before installation" in remote["failure"] and not remote["final_evidence_verified"]
        assert remote["unchanged_release_sha256"] == rig.baseline
        if fault == "denied-before":
            assert not rig.logs and "CP2102 holder check failed" in remote["failure"]
    elif fault in ("worker-cleanup", "release-failure"):
        assert not remote.get("final_evidence_verified") and journal["state"] == "recovery-required"
        assert "leave" not in bench[0]
    else:
        assert "unchanged_release_sha256" not in remote
        assert remote["final_evidence_verified"] and journal["state"] == "closed"
        assert [r["id"] for r in journal["requests"]] == ["candidate-1", "close"]
        assert pilot.dispatched == [pilot.corrected, pilot.release]
    if fault in ("gpio-request", "gpio-release"):
        assert len(rig.gpio.handles) == 2 and all(h.closed for h in rig.gpio.handles)
        assert result["reset"]["status"] == "uncertain"
    if fault in ("stop-after-spend", "lost-pulse", "gpio-request", "gpio-release"):
        with closing(sqlite3.connect(rig.root / "sessions.sqlite")) as db:
            assert db.execute("SELECT state FROM inhibited_work_v1 WHERE step='reset-only'").fetchone() == ("spent",)


@pytest.mark.parametrize("fault,commands", [
    ("hardware-start", 3), ("wrong-rdp", 3), ("blank", 3), ("short", 2), ("oversize", 2),
    ("option-timeout", 2), ("option-error", 3), ("option-drift", 3), ("option-revoke", 2),
    ("option-stale", 3), ("option-reserve", 3), ("missing-proof", 3), ("foreign-proof", 3),
    ("spent-slot", 3),
])
@pytest.mark.parametrize("rig", ["pair", "c01"], indirect=True)
def test_option_refusal_never_admits_candidate_and_still_restores(rig, pilot, bench, monkeypatch, fault, commands):
    rig.fault = fault
    original = hil.HilDfuPermit.record_watchdog

    def save(permit, proof):
        if fault == "missing-proof":
            return
        if fault == "foreign-proof":
            proof = dict(proof, session=str(uuid4()))
        if fault == "option-reserve":
            with permit.db:
                permit.db.execute("UPDATE sessions SET expires=? WHERE id=?",
                                  (hil.hil_clock() + 600, rig.key))
        original(permit, proof)
        if fault == "spent-slot":
            original(permit, proof)
    monkeypatch.setattr(hil.HilDfuPermit, "record_watchdog", save)
    code, remote = rig.execute()
    assert code != 0 and not rig.starts and not rig.workers and not rig.pulses
    assert len(rig.option_commands) == commands
    assert pilot.usb.readbacks == [pilot.release, pilot.release]
    assert len(pilot.downloads) == 1 and pilot.usb.image == pilot.release
    assert remote["final_evidence_verified"] and bench[0][-1] == "leave"
    assert hil.hil_lookup(rig.root, rig.key)["state"] == "closed"
    failed, release = remote["stages"]
    assert failed["status"] == "failed" and release["status"] == "passed"
    assert "watchdog_option" not in release["rom_identity"]
    with closing(sqlite3.connect(rig.root / "sessions.sqlite")) as db:
        assert db.execute("SELECT serial FROM dfu_permits WHERE request='candidate-1'").fetchone() == (None,)
        entry, = db.execute("SELECT evidence FROM lc001_watchdog_v1").fetchone()
        assert failed["watchdog_attempt"] == (json.loads(entry) if entry else None)
    if fault == "hardware-start":
        assert failed["watchdog_attempt"]["wdg_sw"] == 0
        assert "WDG_SW=0" in failed["watchdog_attempt"]["error"]


@pytest.mark.parametrize("fault,commands", [
    ("ambiguous-options", 1), ("wrong-layout", 1), ("wrong-flash", 1), ("option-swap", 2), ("late-swap", 3),
])
@pytest.mark.parametrize("rig", ["pair", "c01"], indirect=True)
def test_lost_option_target_quarantines_both_downloads(rig, pilot, bench, monkeypatch, fault, commands):
    rig.fault = fault
    if fault == "late-swap":
        original = hil.HilDfuPermit.record_watchdog

        def swap(permit, proof):
            original(permit, proof)
            pilot.usb.devnum += 1
        monkeypatch.setattr(hil.HilDfuPermit, "record_watchdog", swap)
    code, remote = rig.execute()
    assert code != 0 and not rig.workers and not rig.pulses and not rig.starts
    assert len(rig.option_commands) == commands and not pilot.downloads
    assert pilot.usb.readbacks == [pilot.release] and "leave" not in bench[0]
    assert hil.hil_lookup(rig.root, rig.key)["state"] == "recovery-required"
    assert not remote.get("final_evidence_verified")


def test_option_replay_recomputes_raw_configuration_and_session_binding(rig, pilot):
    code, remote = rig.execute()
    assert code == 0
    original = remote["stages"][0]["rom_identity"]["watchdog_option"]
    for name, value in (("session", str(uuid4())), ("boot", "other"), ("request", "close"),
                        ("devnum", 17), ("candidate", "f"*64), ("predecessor", "e"*64),
                        ("sha256", "0"*64), ("wdg_sw", True), ("samples", original["samples"][:1]),
                        ("descriptors", original["descriptors"][::-1]),
                        ("observed_utc", "2001-02-03T04:05:06+00:00"), ("policy", dict(original["policy"], alt=0)),
                        ("hardware", None), ("missing", None), ("on-release", None)):
        altered = deepcopy(remote)
        candidate, release = altered["stages"]
        target = candidate["rom_identity"]
        if name == "hardware":
            # Even a matching digest on two identical reads must not admit hardware start.
            raw = "cd" + original["samples"][0][2:]
            target["watchdog_option"].update(wdg_sw=0, samples=[raw]*2, sha256=hashlib.sha256(bytes.fromhex(raw)).hexdigest())
        elif name == "missing":
            del target["watchdog_option"]
        elif name == "on-release":
            release["rom_identity"]["watchdog_option"] = original
        else:
            target["watchdog_option"][name] = value
        altered["production_service"]["parent"]["target"] = deepcopy(target)
        with pytest.raises(ValueError):
            evidence.replay(altered, rig.plan, rig.key, remote["operator"], firmware.file_sha256(pilot.state))


def test_pair_scope_is_not_a_simulation_or_standalone_grant(rig, pilot):
    assert rig.execute()[0] == 0
    grant = pilot.worker["session_grant"]
    original = pilot.last_request
    assert grant(original)["max_attempts"] == 1
    old = "I authorize two passive Production suites and one application reset with motor power inhibited on LC-001"
    for extra in ({"attended_confirmation": old}, {"attended_confirmation": contract.PRODUCTION_SERVICE_CONFIRMATION},
                  {"attended_confirmation": ""}, {"inhibited_pair": {}}, {"bench_mode": False},
                  {"production_service_id": None}, {"app_mcu_id": rig.key}, {"pressure_trains": 2},
                  {"action": "attended-startup"}, {"action": "roundtrip"}, {"reset": "simulation"},
                  {"released_artifact_sha256": "0"*64}, {"machine_uuid": str(uuid4())},
                  {"released_tag_commit": "5"*40}, {"artifact_relative_path": "unreviewed.bin"},
                  {"operator": " "}, {"production_service_id": str(uuid4())}):
        with pytest.raises(ValueError):
            grant(dict(original, **extra))
    for name, value in (("reset", {"count": 2}), ("items", []), ("reserve_s", 599),
                        ("profile", "inhibited-pair-v1"), ("profile", "inhibited-pair-v2"),
                        ("watchdog_option", {"required": False}), ("watchdog", {"live_n": 3, "req_n": 3}),
                        ("profile", "passive-v1"), ("pairs", 200), ("recorder", 2),
                        ("parent", "1"*40), ("source", "2"*40), ("max_attempts", 2)):
        changed = deepcopy(original)
        changed["inhibited_pair"]["plan"][name] = value
        with pytest.raises(ValueError):
            grant(changed)
    standalone = dict(original)
    del standalone["inhibited_pair"]
    for action, phrase in (("safe-pilot", contract.PRODUCTION_SERVICE_CONFIRMATION),
                           ("attended-sustained", contract.APP_PRESSURE["attended-sustained"]),
                           ("attended-2104", contract.ATTENDED_2104), ("roundtrip", None)):
        with pytest.raises(ValueError, match="reserved"):
            grant(dict(standalone, action=action, attended_confirmation=phrase))
    for field, wrong in (("build_stamp", contract.HIL6E_V3_STAMP), ("sha256", contract.HIL6E_V3_IMAGE)):
        changed = deepcopy(original)
        candidate, = changed["pilot_candidates"]
        candidate[field] = wrong
        changed["development_artifact_sha256"] = candidate["sha256"]
        changed["inhibited_pair"]["plan"]["candidate"] = candidate
        with pytest.raises(ValueError):
            grant(changed)


@pytest.mark.parametrize("rig", ["pair", "c01"], indirect=True)
def test_worker_rechecks_bench_source_before_install(rig, pilot):
    rig.fault = "extra-change"
    code, remote = rig.execute()
    assert code != 0 and "Different inhibited source" in remote["failure"]
    assert not pilot.downloads and not rig.pulses and not rig.workers


def test_retired_pair_never_becomes_a_general_candidate(monkeypatch, pilot):
    retired = contract.RETIRED_INHIBITED_IMAGE
    assert retired != contract.INHIBITED_IMAGE
    monkeypatch.setattr(contract, "INHIBITED_PARENT", "c" * 40)
    assert not contract.inhibited_plan(dict(sha256=retired, build_stamp=contract.INHIBITED_STAMP))["admitted"]
    assert not contract.service_image_allowed(retired, inhibited_pair=True)
    assert not contract.service_image_allowed(retired)
    assert contract.peak_recorder(retired) is None
    assert pilot.pilot()[0] == 0
    for digest in (retired, contract.INHIBITED_IMAGE):
        for field in (dict(development_artifact_sha256=digest), dict(pilot_candidates=[dict(sha256=digest)])):
            with pytest.raises(ValueError, match="reserved for the inhibited pair"):
                pilot.worker["session_grant"]({**pilot.last_request, **field})
    # Exercise the Windows pilot selector with actual bytes and a distinct release.
    monkeypatch.setattr(contract, "RETIRED_INHIBITED_IMAGE", hashlib.sha256(pilot.corrected).hexdigest())
    with pytest.raises(ValueError, match="reserved for the inhibited pair"):
        contract.pilot_images(["a" * 40], lambda _: pilot.corrected, pilot.release, single_candidate=True)
    with pytest.raises(ValueError, match="Inhibited pair image"):
        contract.check_pressure_profile(pilot.corrected, 1)


def test_pair_image_does_not_extend_standalone_permissions(monkeypatch):
    monkeypatch.setattr(contract, "C03_PARENT", None)
    monkeypatch.setattr(contract, "C04_PARENT", None)
    monkeypatch.setattr(contract, "D12_PARENT", None)
    monkeypatch.setattr(contract, "D03_PARENT", None)
    image = contract.INHIBITED_IMAGE
    stamp = contract.INHIBITED_STAMP
    candidate = dict(commit="f"*40, build_stamp=stamp, sha256=image)
    monkeypatch.setattr(contract, "INHIBITED_PARENT", "c"*40)
    assert contract.inhibited_plan(candidate)["admitted"]
    assert contract.service_image_allowed(image, inhibited_pair=True)
    assert not contract.service_image_allowed(image)
    assert contract.peak_recorder(image) is None
    for action in contract.APP_PRESSURE:
        with pytest.raises(ValueError):
            contract.app_pressure_preview(action, image)
    for digest in (contract.HIL6E_V3_IMAGE, contract.HIL6E_RECORDER_IMAGE, contract.PRODUCTION_SERVICE_IMAGE,
                   *contract.STAGED_IMAGES.values(), "0"*64):
        assert not contract.service_image_allowed(digest, inhibited_pair=True)
        assert not contract.inhibited_plan(dict(candidate, sha256=digest))["admitted"]
    assert not contract.inhibited_plan(dict(candidate, build_stamp=contract.HIL6E_V3_STAMP))["admitted"]


@pytest.mark.parametrize("change", ["parent", "extra", "firmware", "policy", "stamp", "hash", "release", None])
@pytest.mark.parametrize("c01", [False, True])
def test_source_and_image_pins_checked_locally(monkeypatch, change, c01):
    prefix = "C01" if c01 else "INHIBITED"
    parent, head = "a"*40, "b"*40
    policy = "tools/hil_pilot_contract.py"
    artifact = firmware.ARTIFACT_RELATIVE_PATH
    release = b"Jan  1 2026 00:00:00\0"
    image = getattr(contract, prefix + "_STAMP").encode("ascii") + b"\0"
    if c01:
        monkeypatch.setattr(contract, "EXIT_REVIEW_BUILD", (hashlib.sha256(image).hexdigest(), contract.C01_STAMP))
    # Simulate the complete policy of the chosen passive checkout, even when
    # pytest itself runs on a bench with a separately approved powered pin.
    for scope in ("INHIBITED", "C01", "C02", "C03", "C04", "D12", "D03"):
        monkeypatch.setattr(contract, scope + "_PARENT", parent if scope == prefix else None)
    monkeypatch.setattr(contract, prefix + "_IMAGE", hashlib.sha256(image).hexdigest())
    monkeypatch.setattr(contract, "INHIBITED_RELEASE", hashlib.sha256(release).hexdigest())
    if change == "stamp":
        monkeypatch.setattr(contract, prefix + "_STAMP", contract.HIL6E_V3_STAMP)

    def read(repo, spec):
        if spec.endswith(artifact):
            if spec.startswith("v1.3.1:"):
                return release + (b"x" if change == "release" else b"")
            return image + (b"x" if change == "hash" else b"")
        assert spec.endswith(policy)
        if spec.startswith(parent):
            return f"\n{prefix}_PARENT = None\n".encode()
        return f'\n{prefix}_PARENT = "{parent}"\n'.encode() + (b"x" if change == "policy" else b"")

    def git(repo, cmd, *args):
        if cmd == "tag":
            return ""
        if cmd == "merge-base":
            return args[0]
        if cmd == "rev-list":
            if args[-1] == parent:
                return f"{parent} {'c'*40}"
            return f"{head} {parent}" + (" " + parent if change == "parent" else "")
        assert cmd == "diff"
        if "--no-renames" in args:
            if args[-1] == parent:
                return artifact + ("\ntools/run_selftest.py" if change == "extra" else "")
            return policy
        return "firmware/Core/Src/main.c" if change == "firmware" and "firmware" in args else ""

    monkeypatch.setattr(firmware, "_git_text", git)
    monkeypatch.setattr(firmware, "_git_bytes", read)
    def check():
        return firmware.local_pilot_images([head], "v1.3.1", head, single_candidate=True,
                                           production_service=True, inhibited_pair=not c01, c01=c01)
    if change:
        with pytest.raises(ValueError, match="inhibited"):
            check()
    else:
        assert contract.inhibited_plan(check()[0], c01=c01)["admitted"]
        for options in ({}, {"production_service": True}, {"pressure_trains": 1}):
            with pytest.raises(ValueError, match="reserved" if c01 else "[Ii]nhibited"):
                firmware.local_pilot_images([head], "v1.3.1", head, single_candidate=True, **options)


def test_replay_rejects_mixed_or_incomplete_evidence(rig, pilot):
    _, remote = rig.execute()
    for fault in ("grant", "reset", "swap", "release", "service", "idle", "observer", "holder", "drain", "controller"):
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
        elif fault == "holder":
            b["observer"]["holder"]["sole_reader"] += 1
        elif fault == "drain":
            a["drain_s"] = 0
        else:
            changed["stages"][1]["rom_identity"]["usb_path"] = "other"
        with pytest.raises(ValueError):
            evidence.replay(changed, rig.plan, rig.key, remote["operator"], firmware.file_sha256(pilot.state))


def test_current_head_preview_and_no_standalone_grant(monkeypatch, tmp_path, capsys):
    head = firmware._git_text(firmware.REPO_ROOT, "rev-parse", "HEAD")
    data = firmware._git_bytes(firmware.REPO_ROOT, f"{head}:{firmware.ARTIFACT_RELATIVE_PATH}")
    args = ["--pi-host", "offline.invalid", "--run-id", str(uuid4()), "--output-root", str(tmp_path),
            "--inhibited-pair-candidate", head]
    monkeypatch.setattr(runner, "execute", lambda *a, **kw: pytest.fail("must never dispatch"))
    assert runner.main([*args, "--dry-run"]) == 0
    plan = json.loads(capsys.readouterr().out)
    reviewed = hashlib.sha256(data).hexdigest() == contract.INHIBITED_IMAGE
    assert plan["profile"] == "inhibited-pair-v3" and plan["reset"]["expected"] == "pin"
    assert plan["watchdog"] == dict(arm_result="armed", enabled=1, live_n=4, req_n=4, raw_sr=0,
                                    sticky_ct=0, recovery_boot=0, late_task="none")
    assert plan["reviewed_image"] is reviewed
    assert plan["admitted"] is (reviewed and contract.INHIBITED_PARENT is not None)
    assert len(plan["items"]) == 2 and plan["reset"]["count"] == 1 and plan["pairs"] == 0
    expiry = (datetime.now(timezone.utc) + timedelta(minutes=44)).isoformat()
    grant = contract.PRODUCTION_SERVICE_CONFIRMATION if plan["admitted"] else contract.INHIBITED_CONFIRMATION
    assert runner.main([*args, "--execute", "--operator", "test", "--expires-utc", expiry,
                        "--attended-confirmation", grant]) == 1
    assert "No approved" in capsys.readouterr().err
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("rig", ["pair", "c01"], indirect=True)
@pytest.mark.parametrize("fault", [None, "denied-before", "changed-after", "missing-proof", "swapped"])
def test_timed_runner_uses_only_owner_observers_and_requires_final_status(rig, pilot, tmp_path, monkeypatch, fault):
    rig.fault = fault
    code, remote = rig.execute()
    check_timed_wrapper(rig, pilot, tmp_path, monkeypatch, fault, code, remote)


def check_timed_wrapper(rig, pilot, tmp_path, monkeypatch, fault, code, remote):
    c02 = "c02" in pilot.last_request
    app = next((s for s in contract.APP_CASES if s in pilot.last_request), None)
    action = pilot.last_request["action"]
    wrapper = rig.wrapper
    if fault in ("denied-before", "changed-after"):
        assert code != 0
        if fault == "changed-after":
            remote["bench_exit"]["result"]["restored"] = False
    else:
        assert code == 0, (remote.get("failure"), remote.get("production_service", {}).get("error"))
        assert wrapper["inhibited_grant_sha256"] == remote[action.replace("-", "_") if app or c02 else "production_service"]["parent"]["grant"]
    monkeypatch.setattr(runner.wired, "RELEASE", local.INHIBITED_RELEASE)
    monkeypatch.setattr(runner, "CONFIG_SHA", runner.workflow.canonical_sha256({}))
    monkeypatch.setattr(runner.performance, "capture", lambda *a: pytest.fail("duplicate reader"))
    args = SimpleNamespace(run_id=rig.key, pi_host="offline.invalid", operator=remote["operator"],
        ssh_identity_file=None, expires_utc=(datetime.now(timezone.utc) + timedelta(minutes=44)).isoformat(),
        inhibited_pair_candidate=pilot.commit, inhibited_plan=rig.plan, candidate_image=pilot.last_request["development_artifact_sha256"],
        attended_confirmation=contract.INHIBITED_CONFIRMATION)
    c01 = "c01" in pilot.last_request
    if app:
        setattr(args, app + "_candidate", pilot.commit)
        args.inhibited_pair_candidate = None
        args.attended_confirmation = contract.APP_CONFIRMATIONS[app]
    if c02:
        args.c02_candidate, args.inhibited_pair_candidate = pilot.commit, None
        args.attended_confirmation = contract.C02_CONFIRMATION
    if c01:
        args.c01_candidate, args.inhibited_pair_candidate = pilot.commit, None
        args.attended_confirmation = contract.C01_CONFIRMATION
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
            if fault != "missing-proof":
                device = "56" if fault == "swapped" else "55"
                trial["inhibited_observer"] = dict(commit=pilot.commit, adapter="CP2102 /dev/ttyUSB0 " + device)
            out = json.dumps(trial)
        if folder.name == action:
            assert params["AppState" if app else "C02State" if c02 else "C01State" if c01 else "InhibitedPairState"] == rig.baseline
            assert ("InhibitedPairState" if c01 else "C01State") not in params
            assert params["Attended" + app.upper() + "Id" if app else "AttendedC02Id" if c02 else "ProductionServiceId"] == rig.key
            assert ("ProductionServiceId" in params) != bool(app or c02)
            (child / "roundtrip.json").write_text(json.dumps(wrapper))
            out = "Firmware wrapper elapsed_ms=120000"
        return subprocess.CompletedProcess([], code if folder.name == action else 0, out, "")
    result = runner.execute(args, tmp_path / "timed", started=time.monotonic(), started_utc="now", run=run)
    assert result == (2 if fault else 0)
    assert calls == [action if step == "safe-pilot" else step for step in runner.STEPS
                     if fault != "missing-proof" or step != "safe-pilot"]
    record = json.loads(next((tmp_path / "timed").rglob("timing.json")).read_text())
    if fault == "denied-before":
        assert "CP2102 holder check failed" in record["error"] and "verified unchanged" in record["error"]
    if fault == "changed-after":
        assert "verified unchanged" not in record["error"]
    if fault in ("missing-proof", "swapped"):
        assert "CP2102" in record["error"]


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
    monkeypatch.setattr(contract, "INHIBITED_PARENT", None)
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


def test_exit_refusal_keeps_holder_evidence_and_failed_journal(rig, pilot, monkeypatch):
    control = pilot.worker["bench_control"]

    def custody(request, action):
        if action == "leave":
            assert len(rig.gpio.handles) == 2 and all(h.closed for h in rig.gpio.handles)
            scan = subprocess.CompletedProcess(["fuser"], 0, " 143", "/dev/gpiochip0: F")
            with monkeypatch.context() as patch:
                patch.setattr(lc001_bench, "rom_entries", lambda: [])
                patch.setattr(lc001_bench, "call", lambda *a, **kw: scan)
                lc001_bench.check_holders()
        return control(request, action)
    monkeypatch.setitem(pilot.worker, "bench_control", custody)
    rig.fault = "extra-soft-reset"
    code, remote = rig.execute()
    assert code != 0 and remote["status"] == "failed" and remote["final_evidence_verified"]
    assert remote["production_service"]["items"][1]["status"] == "skipped"
    assert "pids=[143]" in remote["bench_exit_error"] and "/dev/gpiochip0" in remote["bench_exit_error"]
    assert remote["bench_exit_owner_pid"] == os.getpid()
    journal = hil.hil_lookup(rig.root, rig.key)
    assert journal["state"] == "recovery-required"
    assert journal["report"]["bench_exit_owner_pid"] == os.getpid()
    assert [r["id"] for r in journal["requests"]] == ["candidate-1", "close"]
    assert len(pilot.downloads) == 2 and rig.pulses == [200]


def change_watchdog(raw, fault):
    rows = {r["test_id"]: r["metrics"] for r in raw["results"]}
    crash, wd = rows[1041], rows[1042]
    startup = raw.get("startup_reset_report")
    if fault == "software":
        startup["reset_cause"] = 3
        crash["reset"] = "soft"
    elif fault == "recovery":
        wd["recovery_boot"] = 1
        startup["recovery_boot"] = 1
    elif fault == "missing-sr":
        del wd["raw_sr"]
    elif fault == "three":
        wd.update(live_n=3, req_n=3)
    elif fault == "sticky-change":
        crash["sticky_ct"] += 1
        if startup:
            startup["watchdog_sticky_count"] += 1
    elif fault == "raw-change":
        crash["raw_sr"] = 1
        if startup:
            startup["watchdog_raw_sr"] = 1
    elif fault == "clear-history":
        crash.update(sticky=0, sticky_ct=0, raw_sr=0)
        startup.update(reset_flags=1, watchdog_sticky_count=0, watchdog_raw_sr=0)
    elif fault == "stale-install":
        startup["boot_count"] = crash["boot"] = 12
    else:
        field, key, value = fault
        {"wd": wd, "crash": crash, "startup": startup}[field][key] = value


@pytest.mark.parametrize("slot,fault", [
    (0, "software"), (0, "recovery"), (0, "stale-install"), (0, "clear-history"),
    (0, "sticky-change"), (0, ("startup", "watchdog_raw_sr", 1)),
    (1, ("wd", "raw_sr", 3)), (1, "sticky-change"), (1, "three"),
    (2, "missing-sr"), (2, ("wd", "sticky_ct", 1)), (2, "raw-change"),
    (2, ("startup", "watchdog_sticky_count", 11)), (2, ("startup", "reset_flags", 1)),
    (3, "three"), (3, ("wd", "recovery_boot", 1)), (3, ("crash", "raw_sr", 0)),
])
def test_owner_stops_at_first_bad_watchdog_proof(rig, pilot, slot, fault):
    roles = ["candidate-1", "inhibited-item-1-witness", "inhibited-restart", "inhibited-item-2-witness"]

    def mutate(role, raw):
        if role == roles[slot]:
            change_watchdog(raw, fault)

    rig.mutate = mutate
    code, remote = rig.execute()
    assert code != 0 and remote["status"] == "failed"
    assert rig.starts == roles[:slot+1] and len(rig.workers) == (slot+1)//2
    assert rig.pulses == ([200] if slot >= 2 else [])
    assert pilot.dispatched == [pilot.corrected, pilot.release] and remote["final_evidence_verified"]
    assert hil.hil_lookup(rig.root, rig.key)["state"] == "closed"


def test_windows_rechecks_each_watchdog_record_with_fresh_digests(rig, pilot):
    code, original = rig.execute()
    assert code == 0
    for slot in range(4):
        faults = ["missing-sr", "three", "sticky-change", "raw-change", ("wd", "raw_sr", 3),
                  ("wd", "sticky_ct", 1), ("wd", "enabled", True), ("wd", "live_n", 4.0),
                  ("wd", "sticky_ct", False), ("crash", "pending", False), ("crash", "sticky", True),
                  ("crash", "sticky_ct", -1), ("crash", "raw_sr", 2**32)]
        if slot % 2 == 0:
            faults.extend(["software", "recovery", "clear-history", ("startup", "reset_cause", 3),
                           ("startup", "watchdog_raw_sr", 1), ("startup", "reset_flags", 13),
                           ("startup", "watchdog_sticky_count", 11), ("startup", "recovery_boot", False)])
        for fault in faults:
            remote = deepcopy(original)
            item = remote["production_service"]["items"][slot // 2]
            receipt = item["witness" if slot % 2 else "entry"]
            raw = json.loads(base64.b64decode(receipt["raw"]))
            change_watchdog(raw, fault)
            data = json.dumps(raw).encode()
            receipt.update(raw=base64.b64encode(data).decode(), sha256=hashlib.sha256(data).hexdigest())
            if slot == 0:
                remote["stages"][0]["collector_evidence"]["sha256"] = receipt["sha256"]
            # Detect the metric itself, before a downstream receipt mismatch.
            with pytest.raises(ValueError, match="watchdog|Watchdog|startup|crash|history"):
                evidence.replay(remote, rig.plan, rig.key, remote["operator"], firmware.file_sha256(pilot.state))


@pytest.mark.parametrize("part", ["state", "safe"])
def test_baseline_bytes_are_bound_to_the_approved_state(rig, pilot, part):
    code, remote = rig.execute()
    assert code == 0
    baseline = remote["production_service"]["baseline_evidence"]
    baseline[part] = base64.b64encode(base64.b64decode(baseline[part]) + b" ").decode()
    with pytest.raises(ValueError, match="digest"):
        evidence.replay(remote, rig.plan, rig.key, remote["operator"], firmware.file_sha256(pilot.state))


@pytest.mark.parametrize("rig", ["pair", "c01"], indirect=True)
def test_bad_baseline_stops_before_installation(rig, pilot, monkeypatch):
    original = evidence.verify_baseline

    def changed_safe(data, state):
        return original(dict(data, safe=base64.b64encode(b"wrong SAFE").decode()), state)

    monkeypatch.setattr(evidence, "verify_baseline", changed_safe)
    code, remote = rig.execute()
    assert code != 0 and "before installation" in remote["failure"]
    assert "digest changed" in remote["production_service"]["error"]
    assert remote["unchanged_release_sha256"] == rig.baseline == firmware.file_sha256(pilot.state)
    assert not hil.hil_lookup(rig.root, rig.key)["requests"]
    assert not pilot.downloads and not rig.workers and not rig.pulses


def test_released_history_may_be_empty_and_must_agree_with_startup(rig, pilot):
    code, remote = rig.execute()
    assert code == 0
    pair_data = remote["production_service"]
    receipt = pair_data["baseline_evidence"]
    state = json.loads(base64.b64decode(receipt["state"]))
    safe = json.loads(base64.b64decode(receipt["safe"]))

    def seal_baseline():
        raw = json.dumps(safe).encode()
        state["safe_evidence_sha256"] = hashlib.sha256(raw).hexdigest()
        encoded = json.dumps(state).encode()
        sealed = dict(state=base64.b64encode(encoded).decode(), safe=base64.b64encode(raw).decode())
        return evidence.verify_baseline(sealed, hashlib.sha256(encoded).hexdigest())

    history = dict(sticky=0, sticky_ct=0, raw_sr=0)
    crash = next(r["metrics"] for r in safe["results"] if r["test_id"] == 1041)
    crash.update(history)
    with pytest.raises(ValueError, match="release watchdog history"):
        seal_baseline()
    safe["startup_reset_report"].update(watchdog_sticky_count=0, watchdog_raw_sr=0)
    baseline = seal_baseline()
    assert baseline == dict(history=history, boot=12)
    entry = pair_data["items"][0]["entry"]
    raw = json.loads(base64.b64decode(entry["raw"]))
    change_watchdog(raw, "clear-history")
    data = json.dumps(raw).encode()
    entry.update(raw=base64.b64encode(data).decode(), sha256=hashlib.sha256(data).hexdigest())
    assert evidence.verify_entry(pair_data["items"][0], rig.plan, baseline, None)["history"] == history
    for key, value in (("role", "development"), ("source_commit", "0"*40), ("artifact_sha256", "0"*64)):
        old, state[key] = state[key], value
        with pytest.raises(ValueError, match="Wrong inhibited release baseline"):
            seal_baseline()
        state[key] = old
