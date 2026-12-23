"""Closed pilot composition. No hardware, desktop session, real port, root helper or SSH."""
import builtins
from functools import partial
import multiprocessing
import json
import stat
import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from test_hil_d04_development import configured, image
from test_hil_d04_monitored import Bench, BOOT, child, owner_for
from test_pi_water import ready
from tools import firmware_state, hil_pilot_contract as contract, pi_water_sandbox as sandbox
from tools.qualification.hil import d04_launcher as launch, d04_monitored as water, d05_history, exit_evidence


def test_public_pilot_refuses_before_io():
    with pytest.raises(ValueError, match="preview-only"):
        launch.Pilot(None, dict(action="attended-d04", d04={}), None, None)
    with pytest.raises(ValueError, match="preview-only"):
        launch._serial(SimpleNamespace(request=dict(d04={})), [], contract.LC001_UART, 115200)


@pytest.mark.parametrize("fault", [None, "machine", "dirty", "source", "release", "commit", "port", "outside"])
def test_binding(tmp_path, monkeypatch, fault):
    status = ready()
    base = tmp_path.resolve()
    root, work = base / "development" / "store", base / "development-workflow"
    folder = work / "firmware-sessions" / "session"
    root.mkdir(parents=True)
    folder.mkdir(parents=True)
    monkeypatch.setattr(sandbox, "BASE", base)
    monkeypatch.setattr(sandbox, "WORK", work)
    pi = status["pi"]
    pi["firmware_state"].update(production_ready=True, valid=True, role="released", sha256="digest")
    pi["development_worktree"].update(clean=True, detached=True, registered=True)
    selected = pi["development_machine_data"]["selected"]
    selected.update(path=str(root), source_machine_data_root=str(base / "machine-data"),
                    machine_uuid=contract.LC001_MACHINE_UUID)
    config = pi["workflow_config"]["payload"]
    config["development_machine_data_root"] = str(root)
    bound = launch.status_binding(status)
    request = dict(bench_mode=True, port=contract.LC001_UART, windows_transaction_id="session",
                   expected_commit=status["local"]["head"], workflow_config=str(sandbox.CONFIG),
                   firmware_state_path=str(work / "firmware-state.json"), shared_python=str(sandbox.PYTHON),
                   development_repo=str(sandbox.DEV), machine_uuid=contract.LC001_MACHINE_UUID, d04=dict(status=bound))
    if fault == "dirty":
        bound["pi"]["development_worktree"]["clean"] = False
    if fault == "machine":
        request["machine_uuid"] = "another"
    if fault == "source":
        bound["pi"]["development_machine_data"]["selected"]["source_machine_data_root"] = str(root)
    if fault == "release":
        bound["pi"]["firmware_state"]["role"] = "development"
    if fault == "commit":
        request["expected_commit"] = "wrong"
    if fault == "port":
        request["port"] = "/dev/ttyUSB0"
    if fault == "outside":
        folder = base
    args = request, config, SimpleNamespace(sha256="digest"), folder
    if fault:
        with pytest.raises((ValueError, RuntimeError)):
            launch.check_status(*args)
    else:
        context = launch.check_status(*args)
        assert context["store_id"] == selected["store_id"] and context["data_root"] == str(root)


@pytest.mark.parametrize("fault", [None, "port", "boot", "session", "node", "busy", "incomplete"])
def test_owner_checks_each_inventory(monkeypatch, fault):
    owner = SimpleNamespace(boot="boot", id="session", clock=lambda: 3)
    reply = dict(node=[1, 2, 3], boot_id=owner.boot, reservation=owner.id, port=contract.LC001_UART, idle=True)
    control = Mock(return_value=dict(result=reply))
    monkeypatch.setattr(water, "approved", lambda *args: True)
    check = launch.IdleUART(owner, {}, control)
    assert check()
    control.assert_called_once_with({}, "uart-idle")
    if fault:
        reply.update(dict(port=dict(port="/dev/ttyUSB0"), boot=dict(boot_id="another"),
                          session=dict(reservation="other"), node=dict(node=[1, 3, 3]), busy=dict(idle=False),
                          incomplete=dict(node=[1, True, 3]))[fault])
        with pytest.raises(ValueError):
            check()
        assert len(check.observations) == 1


@pytest.mark.parametrize("fault", [None, "port", "descriptor", "mode", "replaced", "timeout"])
def test_exclusive_open(monkeypatch, fault):
    expected = SimpleNamespace(st_mode=stat.S_IFCHR, st_dev=1, st_ino=2, st_rdev=3)
    changed = SimpleNamespace(st_mode=stat.S_IFREG if fault == "mode" else stat.S_IFCHR,
                              st_dev=1, st_ino=2, st_rdev=3 if fault == "mode" else 4)
    raw = Mock()
    factory = Mock(return_value=raw)
    monkeypatch.setitem(sys.modules, "serial", SimpleNamespace(Serial=factory))
    monkeypatch.setattr(water, "authority", lambda req: None)
    monkeypatch.setattr(launch, "Path", lambda p: SimpleNamespace(
        lstat=lambda: changed if fault == "mode" or (fault == "replaced" and factory.called) else expected))
    monkeypatch.setattr(launch, "os", SimpleNamespace(fstat=lambda fd: changed if fault == "descriptor" else expected))

    def open_once():
        return launch._serial(SimpleNamespace(request={}), [1, 2, 3],
                              "other" if fault == "port" else contract.LC001_UART, 115200,
                              timeout=.1, write_timeout=5 if fault == "timeout" else .25, exclusive=True)
    if fault:
        with pytest.raises(ValueError):
            open_once()
        assert raw.close.call_count == factory.call_count == int(fault in ("descriptor", "replaced"))
    else:
        assert open_once() is raw and not raw.close.called


def test_reject_history_reuse(tmp_path):
    (tmp_path / "history").mkdir()
    with pytest.raises(FileExistsError):
        d05_history.prepare(tmp_path)


def simulated_worker(pipe, status, target, installation, *, node, build, fault):
    assert node == [1, 2, 3]
    child(pipe, status, target, installation, build, fault)


def offscreen(pipe, name, session, fault):
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication, QLabel
    from test_hil_d04_operator import observe, active
    from tools.qualification.hil.d04_operator import Panel

    class Scripted(Panel):
        def _observe(self, prompt, monitor, title, detail):
            def click():
                dialog = active()
                if "stage" not in prompt or (fault == "unclear" and prompt["stage"] == "loaded"):
                    dialog.reject()
                else:
                    assert prompt["stage"] == ("open", "loaded", "withdrawn")[self.index]
                    assert any(f"{self.index+1} of 3" in l.text() for l in dialog.findChildren(QLabel))
                    observe(dialog).click()
            QTimer.singleShot(100, click)
            return super()._observe(prompt, monitor, title, detail)

    qt = QApplication([])
    qt.setQuitOnLastWindowClosed(False)
    with pipe:
        launch._serve_panel(pipe, Scripted.attending(name, session))


def closed_screen(pipe, name, session):
    with pipe:
        launch.d04_channel.send(pipe, "ready", [name, session])


def test_display_loss_and_owner_abandonment_release_child():
    before = {c.pid for c in multiprocessing.active_children()}
    with launch._desktop("Tester", "one", closed_screen) as panel:
        panel.process.join(5)
        with pytest.raises(ValueError, match="desktop lost"):
            panel.check()
    with pytest.raises(RuntimeError, match="pre-install stop"):
        with launch._desktop("Tester", "two", offscreen, None) as panel:
            panel.check()
            raise RuntimeError("pre-install stop")
    assert {c.pid for c in multiprocessing.active_children()} <= before


@pytest.mark.parametrize("fault", [None, "bad-debug", "unclear", "postflight"])
def test_launch(tmp_path, configured, image, monkeypatch, fault):
    bench = Bench(tmp_path, configured, image["image"], monkeypatch, fault)
    request = bench.request
    request["d04"]["status"] = configured
    monkeypatch.setattr(launch, "check_status", lambda *args: bench.context)
    monkeypatch.setattr(launch, "_panel", lambda owner, *args:
                        launch._desktop(request["operator"], owner.id, offscreen, fault))
    monkeypatch.setattr(launch, "_worker", partial(simulated_worker, build=exit_evidence.BUILD, fault=fault))
    with owner_for(bench) as owner:
        def check(r, action):
            assert r is request and action == "uart-idle"
            ok = fault != "postflight" or "restore" not in bench.calls
            return dict(result=dict(node=[1, 2, 3], boot_id=BOOT, reservation=owner.id,
                                    port=contract.LC001_UART, idle=ok))

        pilot = launch.Pilot(owner, request, tmp_path, check)
        commands = iter([0, None])

        def dispatch(index):
            before = {c.pid for c in multiprocessing.active_children()}
            assert index == 0
            args = {}, bench.image, bench.released, bench.continuity, bench.install, bench.collect
            original = builtins.__import__

            def guard(name, *a, **kw):
                if name.split(".")[0] in {"Machine_FreeRTOS", "PySide6", "cv2", "pandas", "numpy"}:
                    pytest.fail(f"Mount-dependent library imported by Water owner: {name}")
                return original(name, *a, **kw)

            with monkeypatch.context() as imports:
                imports.setattr(builtins, "__import__", guard)
                if fault in ("bad-debug", "unclear"):
                    with pytest.raises(ValueError):
                        pilot.dispatch(*args)
                else:
                    pilot.dispatch(*args)
            assert {c.pid for c in multiprocessing.active_children()} <= before
            with pytest.raises(ValueError, match="Spent"):
                pilot.dispatch(*args)

        def restore():
            pilot.before_restore()
            return bench.restore()

        def close():
            owner.execute("close", "restore", owner.release, restore, timeout_s=340)

        if fault == "unclear":
            from tools.pi_hil_session import HilMachineBusy
            with pytest.raises(HilMachineBusy):
                owner.serve(lambda seconds: next(commands), dispatch, close)
            assert "restore" not in bench.calls and pilot.result["clearance"] == "unconfirmed"
            owner.finish(pilot.evidence(), verified=False)
            return
        owner.serve(lambda seconds: next(commands), dispatch, close)
        assert bench.calls.count("install") == bench.calls.count("restore") == 1
        state = firmware_state.load_state(bench.state)
        if fault == "postflight":
            with pytest.raises(ValueError, match="UART holder"):
                pilot.postflight(state)
            assert "postflight" not in pilot.evidence()
            owner.finish(pilot.evidence(), verified=False)
            return
        pilot.postflight(state)
        saved = pilot.evidence()
        assert saved["postflight"] == dict(released=state.sha256, uart_idle=True)
        assert saved["status"] == ("failed" if fault else "passed") and saved["recovery"]["verified"]
        assert saved["grant_sha256"] == owner.inhibited_grant and len(saved["uart"]) == 6
        assert request["attended_confirmation"] not in json.dumps(saved)
        assert json.loads(saved["decisions"][0][2])["source"] == "chat-readiness"
        assert (pilot.receipt is None) == bool(fault)
        if not fault:
            check_windows(saved, request, owner, bench, state)
        owner.finish(saved, verified=True)


def check_windows(saved, request, owner, bench, state):
    from tools.qualification.hil.d04_evidence import replay
    close, = owner.conn.execute("SELECT receipt FROM requests WHERE session=? AND id='close'", (owner.id,)).fetchone()
    first = dict(saved["candidate"], source_commit=bench.candidate["commit"])
    remote = dict(action="attended-d04", transaction_id=owner.id, windows_transaction_id=owner.id,
                  status="passed", attendance=dict(status="live"), stages=[first, json.loads(close)],
                  final_evidence_verified=True, final_firmware_role="released", postflight=dict(processes=[]),
                  firmware_state_before=dict(sha256=bench.released.sha256),
                  firmware_state_after=dict(role="released", sha256=state.sha256),
                  bench_exit=dict(result=dict(restored=True, released_state_sha256=state.sha256)),
                  attended_d04=saved)
    serialized = json.dumps(remote)
    args = request["d04"]["plan"], owner.id, request["operator"], state.sha256
    opts = dict(image=bench.image, confirmation=request["attended_confirmation"], grant_sha256=owner.inhibited_grant)
    report = json.loads(serialized)
    verified = replay(report, *args, **opts)
    assert verified["status"] == "passed" and verified["service"] == saved["service"]
    assert verified["coverage"]["qualified"] is False and len(verified["runs"]) == 3
    assert [w["well"] for w in verified["wells"]] == ["A1", "B1", "C1", "D1"]
    assert set(verified["history"]) == {"idle", "busy", "repeat", "refresh"}
    assert json.dumps(report) == serialized
    for bad in [dict(confirmation="changed"), dict(grant_sha256="a" * 64), dict(image=b"bad")]:
        with pytest.raises(ValueError):
            replay(report, *args, **(opts | bad))
    for change in ("uart", "grant", "approvals", "raw", "service", "clearance", "release", "reader", "attendance",
                   "firmware", "verdict", "mixed"):
        changed = json.loads(serialized)
        item = changed["attended_d04"]
        if change == "uart":
            item["uart"][2]["node"][0] += 1
        elif change == "grant":
            item["work_grant"]["request"]["operator"] = "different"
        elif change == "approvals":
            item["decisions"].reverse()
        elif change == "raw":
            item["recording"] = "YWJj"
        elif change == "service":
            item["service"] = "a" * 64
        elif change == "clearance":
            item["clearance"] = "unconfirmed"
        elif change == "release":
            item["recovery"]["evidence"]["safe"] = "YWJj"
        elif change == "reader":
            item["item"]["observer"]["holder"]["adapter"] = "other"
        elif change == "attendance":
            changed["attendance"]["status"] = "lost"
        elif change == "firmware":
            changed["stages"][0]["source_commit"] = "different"
        elif change == "verdict":
            item["status"] = "review"
        else:
            changed["attended_d03"] = {}
        with pytest.raises(ValueError):
            replay(changed, *args, **opts)
