"""No network or hardware. Exercise the Pi owner, its journal and independent OS processes."""

import base64
import json
import os
from pathlib import Path
from queue import Queue
import subprocess
import sys
import threading
import time
from uuid import uuid4

import pytest

from test_hil_crash_retest import OfflinePrinter, firmware
import pi_hil_session as session


@pytest.fixture
def printer(tmp_path, monkeypatch):
    return OfflinePrinter(tmp_path, monkeypatch)


def test_lost_reply_redelivery_and_close_return_original_receipt(printer, capsys):
    printer.candidate = printer.corrected
    code, path, windows = printer.attempt()
    assert code == 0
    original = printer.last_request.copy()
    capsys.readouterr()
    for flag in ("--status-of", "--close-of", "--close-of"):
        assert firmware.main(["--pi-host", "offline.invalid", flag, str(path)]) == 0
        receipt = json.loads(capsys.readouterr().out)
        assert receipt["state"] == "closed"
        assert receipt["report"] == windows["remote_roundtrip"]
        assert [r["stage"] for r in receipt["requests"]] == ["candidate", "restore"]
    assert printer.worker["firmware_session"](original) == receipt["report"]
    with pytest.raises(RuntimeError, match="different request"):
        printer.worker["firmware_session"](dict(original, released_tag="v-other"))
    assert printer.dispatched == [printer.corrected, printer.release]
    durable = json.loads(printer.state.read_bytes())
    assert durable["role"] == "released" and durable["artifact_sha256"] == original["released_artifact_sha256"]
    assert firmware.file_sha256(Path(durable["safe_evidence_path"])) == durable["safe_evidence_sha256"]
    assert receipt["report"]["stages"][-1]["safe_validation"]["result_count"] == 30


def test_close_signal_during_candidate_releases_once_and_other_launch_is_blocked(printer, monkeypatch):
    printer.candidate = printer.corrected
    shell = printer.worker["run"]
    root = printer.root / "control"
    close_states = []

    def intercept(args, **kwargs):
        if args[0] == "bash":
            receipt = session.hil_lookup(root, printer.last_request["windows_transaction_id"])
            close_states.append(receipt["state"])
            assert receipt["requests"][-1]["state"] == "started"
            assert printer.worker["firmware_session"]({"action": "session-close",
                "windows_transaction_id": receipt["session_id"]})["state"] == receipt["state"]
            with pytest.raises(RuntimeError, match="occupied"):
                with session.hil_machine_lock(root):
                    pytest.fail("a competing process acquired the machine")
        return shell(args, **kwargs)

    monkeypatch.setitem(printer.worker, "run", intercept)
    assert printer.attempt()[0] == 0
    assert close_states == ["open", "closing"]
    assert printer.dispatched == [printer.corrected, printer.release]


@pytest.mark.parametrize("failure", ["unsettled_process", "changed_target"])
def test_close_blocks_unsafe_restore_and_preserves_outstanding_claim(printer, monkeypatch, failure):
    shell = printer.worker["run"]

    def intercept(args, **kwargs):
        result = shell(args, **kwargs)
        if args[0] == "bash" and printer.dispatched[-1] == printer.broken:
            if failure == "unsettled_process":
                raise printer.worker["HilCleanupUnverified"]("simulated process did not stop")
            pointer = Path(printer.payload["development_machine_data_root"]) / "active_machine.json"
            active = json.loads(pointer.read_bytes())
            pointer.write_text(json.dumps(dict(active, machine_uuid=str(uuid4()))))
        return result

    monkeypatch.setitem(printer.worker, "run", intercept)
    code, _, report = printer.attempt()
    assert code == 2 and printer.dispatched == [printer.broken]
    receipt = session.hil_lookup(printer.root / "control", report["transaction_id"])
    assert receipt["state"] == "recovery-required" and not receipt["report"]["final_evidence_verified"]


def test_failed_released_safe_quarantines_machine_until_explicit_verified_recovery(printer, monkeypatch):
    printer.candidate = printer.corrected
    shell = printer.worker["run"]

    def fail_restore(args, **kwargs):
        result = shell(args, **kwargs)
        if args[0] == "bash" and printer.dispatched[-1] == printer.release:
            result.returncode = 5
        return result

    monkeypatch.setitem(printer.worker, "run", fail_restore)
    code, _, failed = printer.attempt()
    root = printer.root / "control"
    key = failed["transaction_id"]
    assert code == 2 and session.hil_lookup(root, key)["state"] == "recovery-required"
    assert json.loads(printer.state.read_bytes())["role"] == "recovery-required"
    assert session.hil_request_close(root, key)["state"] == "recovery-required"
    original = printer.last_request.copy()
    with pytest.raises(RuntimeError, match="reconciliation"):
        printer.worker["firmware_session"](dict(original, windows_transaction_id=str(uuid4())))
    with pytest.raises(RuntimeError, match="reconciliation"):
        printer.worker["firmware_session"](dict(original, action="restore-released", port="other",
                                                windows_transaction_id=str(uuid4())))
    assert printer.dispatched == [printer.corrected, printer.release]
    # The real restore-only worker checks the pinned tag and durable state itself.
    monkeypatch.setitem(printer.worker, "run", shell)
    recovery = printer.worker["firmware_session"](dict(original, action="restore-released",
                                                       windows_transaction_id=str(uuid4())))
    assert recovery["status"] == "passed" and recovery["final_firmware_role"] == "released"
    assert session.hil_lookup(root, key)["state"] == "reconciled"
    assert session.hil_lookup(root, key)["report"]["status"] == "failed"
    assert printer.dispatched == [printer.corrected, printer.release, printer.release]


GRANT = {"candidates": ["A", "B"], "max_attempts": 2, "restore_on_close": True}


def open_owner(root, key, clock, boot="test-boot"):
    return session.PiHilSession.open(root, key, GRANT, boot=boot, clock=clock, duration=9,
                                     reserve=4, recovery_binding={"release": "R"})


def test_production_and_development_guards_conflict_with_firmware_in_both_orders(tmp_path, monkeypatch):
    checkout = tmp_path / "production"
    root = tmp_path / "control"
    monkeypatch.setattr(session, "HIL_PRODUCTION_CHECKOUT", checkout)
    monkeypatch.setattr(session, "hil_is_printer_host", lambda: False)
    monkeypatch.setattr(session, "hil_control_root", lambda: root)
    with session.hil_production_guard(checkout), session.hil_production_guard(checkout / "tools"):
        with pytest.raises(session.HilMachineBusy):
            with session.hil_machine_lock(root):
                pytest.fail("HIL admitted while app/updater owns the device")
    with session.hil_machine_lock(root):
        with pytest.raises(session.HilMachineBusy):
            with session.hil_production_guard(checkout):
                pytest.fail("production admitted during HIL")
        with session.hil_production_guard(tmp_path / "windows-simulation"):
            pass


def test_normal_app_updater_and_attended_launch_entrypoints_refuse_active_owner(tmp_path, monkeypatch):
    import App
    import dfu_update
    import pi_development_hardware as hardware
    from tools import pi_hil_session as production
    from tools import update_and_restart as updater

    root = tmp_path / "control"
    checkout = tmp_path / "production"
    checkout.mkdir()
    monkeypatch.setattr(App, "REPO_ROOT", checkout)
    monkeypatch.setattr(production, "HIL_PRODUCTION_CHECKOUT", checkout)
    monkeypatch.setattr(production, "hil_control_root", lambda: root)
    monkeypatch.setattr(production, "hil_is_printer_host", lambda: True)
    monkeypatch.setattr(dfu_update, "_write_image", lambda *args: pytest.fail("competing DFU reached writer"))
    monkeypatch.setattr(App, "run_application", lambda: pytest.fail("application started during HIL"))
    monkeypatch.setattr(updater, "run_configured_updater", lambda cfg: pytest.fail("updater started during HIL"))
    worker = {"__name__": "offline_attended_launcher"}
    exec(hardware.REMOTE_WORKER, worker)
    worker.update(hil_control_root=lambda: root, run_hardware_request=lambda req: pytest.fail("hardware launched"))
    with session.hil_machine_lock(root):
        assert App.main() == App.EXIT_RECOVERY_REQUIRED
        assert updater.main(["--repo-root", str(checkout), "--no-relaunch"]) == updater.EXIT_CODES[updater.STATUS_RECOVERY_REQUIRED]
        monkeypatch.setattr(App, "REPO_ROOT", tmp_path / "development")
        assert App.main() == App.EXIT_RECOVERY_REQUIRED
        assert updater.main(["--repo-root", str(tmp_path / "development"), "--no-relaunch"]) == updater.EXIT_CODES[updater.STATUS_RECOVERY_REQUIRED]
        for args in ([], ["--manual"]):
            with pytest.raises(SystemExit) as refused:
                dfu_update.main(args)
            assert refused.value.code == 2
        with pytest.raises(production.HilMachineBusy):
            dfu_update.reset_board()
        monkeypatch.setattr(sys, "argv", ["worker", base64.urlsafe_b64encode(b'{"action":"launch"}').decode()])
        with pytest.raises(RuntimeError, match="occupied"):
            worker["main"]()


@pytest.mark.parametrize("reason", ["expiry", "close"])
def test_idle_owner_serves_one_grant_and_closes_with_recovery_reserve(tmp_path, reason):
    clock = [10.0]
    key = str(uuid4())
    flashes = []
    returns = []
    with open_owner(tmp_path, key, lambda: clock[0]) as owner:
        inbox = iter(["A", "A", "B"])

        def receive(timeout):
            request = next(inbox, session.HIL_IDLE)
            if request is session.HIL_IDLE:
                clock[0] += timeout
                if reason == "close":
                    assert session.hil_request_close(tmp_path, key)["close_requested"]
            return request

        def flash(image):
            flashes.append(image)
            return {"image": image, "status": "failed" if image == "A" else "passed"}

        def candidate(image):
            returns.append(owner.execute(image, "candidate", image, lambda: flash(image), timeout_s=1))

        def close():
            with pytest.raises(RuntimeError):
                owner.execute("late", "candidate", "B", lambda: flash("late"), timeout_s=1)
            result = owner.execute("close", "restore", "R", lambda: flash("R"), timeout_s=3)
            assert owner.execute("close", "restore", "R", lambda: flash("duplicate"), timeout_s=3) == result
            owner.finish(result, verified=True)

        owner.serve(receive, candidate, close)
    assert returns[0] == returns[1] == {"image": "A", "status": "failed"}
    assert flashes == ["A", "B", "R"]
    assert clock[0] == (15 if reason == "expiry" else 11)
    assert session.hil_lookup(tmp_path, key)["state"] == "closed"


def test_ambiguous_request_and_expired_recovery_do_not_write_again(tmp_path):
    clock = [10.0]
    key = str(uuid4())
    flashes = []
    with open_owner(tmp_path, key, lambda: clock[0]) as owner:
        def interrupted():
            flashes.append("A")
            raise OSError("lost receipt")
        with pytest.raises(OSError):
            owner.execute("1", "candidate", "A", interrupted, timeout_s=1)
        with pytest.raises(RuntimeError, match="uncertain"):
            owner.execute("1", "candidate", "A", interrupted, timeout_s=1)
        with pytest.raises(RuntimeError, match="different"):
            owner.execute("1", "candidate", "B", interrupted, timeout_s=1)
        with pytest.raises(RuntimeError, match="unresolved"):
            owner.execute("2", "candidate", "B", interrupted, timeout_s=1)
        clock[0] = 20
        with pytest.raises(RuntimeError, match="insufficient authorization"):
            owner.execute("close", "restore", "R", interrupted, timeout_s=1)
    assert flashes == ["A"]


@pytest.mark.parametrize("stage", ["candidate", "restore"])
def test_os_process_death_fences_reconnect_and_other_process(tmp_path, stage):
    key = str(uuid4())
    program = """
import json, os, sys
from pathlib import Path
from pi_hil_session import PiHilSession
root, key, kind = Path(sys.argv[1]), sys.argv[2], sys.argv[3]
grant = {"candidates": ["A"], "max_attempts": 1, "restore_on_close": True}
with PiHilSession.open(root, key, grant, boot="boot1", clock=lambda: 10, duration=9,
                       reserve=4, recovery_binding={"release": "R"}) as owner:
    def physical():
        print("dispatched", flush=True)
        sys.stdin.readline()
        os._exit(23)
    owner.execute("req", kind, "A" if kind == "candidate" else "R", physical, timeout_s=1)
"""
    env = dict(os.environ, PYTHONPATH=str(firmware.REPO_ROOT / "tools"), PYTHONDONTWRITEBYTECODE="1")
    with subprocess.Popen([sys.executable, "-c", program, str(tmp_path), key, stage], stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env) as child:
        ready = Queue()
        threading.Thread(target=lambda: ready.put(child.stdout.readline()), daemon=True).start()
        try:
            assert ready.get(timeout=10).strip() == "dispatched"
            assert session.hil_lookup(tmp_path, key)["requests"][0]["state"] == "started"
            with pytest.raises(RuntimeError, match="occupied"):
                with session.hil_machine_lock(tmp_path):
                    pytest.fail("second OS process acquired the same machine")
        finally:
            child.communicate("\n", timeout=10)
        assert child.returncode == 23
    assert session.hil_lookup(tmp_path, key)["requests"][0]["state"] == "started"
    with pytest.raises(RuntimeError, match="reconciliation"):
        with open_owner(tmp_path, str(uuid4()), lambda: 0.0, boot="rebooted"):
            pytest.fail("reboot erased an outstanding request")
    with session.hil_machine_lock(tmp_path), pytest.raises(RuntimeError, match="outstanding"):
        session.hil_require_idle(tmp_path)


def test_detached_owner_restores_after_transport_process_is_killed(printer):
    # Build the ordinary host request, then run a fresh transaction through the
    # actual detached worker bootstrap. Only hardware, Git and the clock are fakes.
    printer.attempt()
    key = str(uuid4())
    request = dict(printer.last_request, windows_transaction_id=key)
    token = base64.urlsafe_b64encode(json.dumps(request).encode()).decode()
    root = printer.root
    marker = root / "simulated-flashes"
    proceed = root / "release-simulated-transport"
    setup = f"""
from pathlib import Path
import sys
sys.path.insert(0, {str(firmware.REPO_ROOT / 'tests')!r})
from test_hil_crash_retest import OfflinePrinter
import pytest
root = Path({str(root)!r})
hil_control_root = lambda: root / "control"
if sys.argv[2:] == ["owner"]:
    printer = OfflinePrinter(root, pytest.MonkeyPatch())
    for symbol in ("pi_boot_id", "hil_clock", "git_text", "git_bytes", "worktree_state", "relevant_processes"):
        globals()[symbol] = printer.worker[symbol]
    def run(args, **kwargs):
        if args[0] == "bash":
            data = Path(args[args.index("--bin") + 1]).read_bytes()
            with (root / "simulated-flashes").open("a") as stream:
                print("candidate" if data == printer.broken else "release", file=stream)
            if data == printer.broken:
                deadline = time.monotonic() + 15
                while not (root / "release-simulated-transport").exists():
                    if time.monotonic() >= deadline:
                        raise RuntimeError("test barrier timed out")
                    time.sleep(.02)
        return printer.run_command(args, **kwargs)
"""
    source = firmware.REMOTE_FIRMWARE_ROUNDTRIP.replace('if __name__ == "__main__":', setup + '\nif __name__ == "__main__":')
    bootstrap = "SESSION_WORKER_SOURCE = " + repr(source) + "\nexec(SESSION_WORKER_SOURCE)\n"
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
    with subprocess.Popen([sys.executable, "-B", "-", token], stdin=subprocess.PIPE, stderr=subprocess.PIPE,
                          stdout=subprocess.DEVNULL, env=env) as transport:
        try:
            with transport.stdin:
                transport.stdin.write(bootstrap.encode("utf-8"))
            deadline = time.monotonic() + 12
            while not marker.exists() and transport.poll() is None and time.monotonic() < deadline:
                time.sleep(.02)
            assert marker.exists(), transport.stderr.read() if transport.poll() is not None else "no worker dispatch"
            transport.kill()
            transport.wait(timeout=5)
            receipt = session.hil_lookup(root / "control", key)
            assert receipt["requests"][0]["state"] == "started"
            with pytest.raises(RuntimeError, match="already claimed"):
                printer.worker["firmware_session"](request)
        finally:
            proceed.touch()
    deadline = time.monotonic() + 12
    while time.monotonic() < deadline:
        settled = session.hil_lookup(root / "control", key)
        if settled["state"] == "closed":
            break
        time.sleep(.02)
    assert settled["state"] == "closed" and settled["report"]["final_evidence_verified"]
    assert settled["report"]["final_firmware_role"] == "released"
    assert printer.worker["firmware_session"](request) == settled["report"]
    assert marker.read_text().splitlines() == ["candidate", "release"]
