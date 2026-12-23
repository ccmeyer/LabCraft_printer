"""Offscreen Pi Water regression. Never uses a physical transport or SSH."""

import json
import os
from pathlib import Path
import subprocess
import sys

if __name__ in {"__main__", "__mp_main__"}:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from tools import run_water_rehearsal as runner
    runner.isolate()
    if __name__ == "__main__":
        for blocked in (sys.modules["serial"].Serial, sys.modules["serial.tools.list_ports"].comports,
                        sys.modules["dfu_update"].reset_board, sys.modules["dfu_update_worker"].DfuUpdateWorker):
            try:
                blocked()
            except RuntimeError:
                continue
            raise AssertionError("Device factory available")
        result = runner.rehearse(json.loads(sys.stdin.read()), Path(sys.argv[1]))
        print(json.dumps(result))
        sys.exit(0)

import pytest

from test_hil_d04_development import configured
from tools import pi_development_workflow as workflow, run_water_rehearsal as runner


def test_isolated_water(configured, tmp_path):
    completed = subprocess.run([sys.executable, "-I", "-B", __file__, str(tmp_path)],
                               input=json.dumps(configured), capture_output=True, text=True,
                               env=dict(os.environ, QT_QPA_PLATFORM="offscreen"), timeout=150)
    assert completed.returncode == 0, completed.stderr[-3000:] + completed.stdout[-500:]
    summary = json.loads(completed.stdout.splitlines()[-1])
    assert summary["recovery"] == "recovery-required" and summary["lookups"] == 5
    assert summary["decisions"] == ["fixture", "open", "loaded", "withdrawn"]
    assert summary["credits"] == [[w, 10] for w in ("A1", "B1", "C1", "D1")]
    assert not summary["physical_qualification"] and summary["simulated_restore"]
    assert summary["transport"] == "simulated-reader-v2"
    assert summary["history_jobs"] == ["idle", "busy", "repeat", "cancel", "refresh"]
    assert (tmp_path / "interrupted/interrupted.sqlite").is_file()


def test_copy_is_exact_and_private(tmp_path):
    from hashlib import sha256
    src, copy = tmp_path / "src", tmp_path / "copy"
    src.mkdir()
    copy.mkdir()
    (src / "saved").write_bytes(b"x")
    rows = [dict(relative_path="saved", raw_sha256=sha256(b"x").hexdigest(), size=1)]
    digest = sha256(json.dumps(rows, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    expected = dict(valid=True, file_count=1, tree_sha256=digest)
    runner.copy_store(src, copy, expected)
    (copy / "saved").write_bytes(b"y")
    assert (src / "saved").read_bytes() == b"x"
    with pytest.raises(ValueError, match="empty"):
        runner.copy_store(src, copy, expected)
    other = tmp_path / "other"
    other.mkdir()
    with pytest.raises(ValueError, match="differs"):
        runner.copy_store(src, other, dict(expected, tree_sha256="0" * 64))


def test_fixed_sandbox(tmp_path):
    from tools import pi_water_sandbox as sandbox
    store = sandbox.BASE / "development" / "data"
    trace = tmp_path / "trace"
    cmd = sandbox.command(store, tmp_path, trace)
    assert "--unshare-all" in cmd and "--die-with-parent" in cmd and "--dev" in cmd
    assert cmd[cmd.index(str(store))-1:cmd.index(str(store))+4] == [
        "--ro-bind", str(store), "/tmp/water-input", "--tmpfs", str(store)]
    assert cmd.count("--bind") == 1 and cmd[cmd.index("--bind")+1] == str(tmp_path)
    assert cmd[-3:-1] == ["-I", "-B"] and "--enable-hardware" not in cmd
    trace.write_text("openat /dev/null")
    assert not sandbox.forbidden(trace)
    trace.write_text("/dev/ttyAMA0 /dev/ttyUSB0 /dev/bus/usb /dev/video0 /dev/gpiochip0 dfu-util")
    assert len(sandbox.forbidden(trace)) == 6


def ready():
    from test_pi_development_workflow import _local, _runtime_ready_remote
    remote = _runtime_ready_remote(configured=True, selection_source="configured")
    selected = remote["development_machine_data"]["selected"]
    selected["machine_uuid"] = "example"
    return workflow.build_report(action="status", local=_local(), remote=remote)


@pytest.mark.parametrize("fault", [None, "commit", "decision", "live", "evidence", "old", "restore", "history", "autoclose", "root", "reviewer"])
def test_water_ssh(monkeypatch, fault):
    import base64
    from types import SimpleNamespace
    from uuid import uuid4
    status = ready()
    target = status["pi"]["development_machine_data"]["selected"]
    head = status["local"]["head"]

    def run(cmd, *, input_text, timeout_seconds):
        assert fault not in {"autoclose", "root"}
        assert input_text == workflow.REMOTE_LAUNCH and timeout_seconds > 300
        assert cmd[-5:-1] == ["python3", "-I", "-B", "-"]
        request = json.loads(base64.urlsafe_b64decode(cmd[-1]))
        assert request["water_status"] == status and request["launch_mode"] == "water"
        receipt = dict(owner=1, worker=2, interrupted_worker=3, machine=target["machine_uuid"],
                       store=target["store_id"], commit=head, physical_qualification=False,
                       decisions=["fixture", "open", "loaded", "withdrawn"], completed=str(uuid4()),
                       interrupted=str(uuid4()), recovery="recovery-required", lookups=5,
                       credits=[[name, 10] for name in ("A1", "B1", "C1", "D1")],
                       copy_sha256=target["development_tree_evidence"]["tree_sha256"],
                       transport="simulated-reader-v2", simulated_restore=True, recording_sha256="a"*64,
                       history_jobs=["idle", "busy", "repeat", "cancel", "refresh"])
        if fault == "old":
            del receipt["transport"]
        if fault == "restore":
            receipt["simulated_restore"] = False
        if fault == "history":
            receipt["history_jobs"].pop()
        if fault == "reviewer":
            assert request["water_reviewer"] == "Test operator"
            receipt["reviewer"] = "other"
        if fault == "commit":
            receipt["commit"] = "b" * 40
        if fault == "decision":
            receipt["decisions"].pop()
        if fault == "live":
            receipt["physical_qualification"] = True
        response = dict(status="passed", launch_mode="water", water=receipt,
                        exit_code=0, forbidden_hardware_matches=[], development_data_changed_paths=[])
        if fault == "evidence":
            del response["water"]
        return SimpleNamespace(stdout=json.dumps(response))

    monkeypatch.setattr(workflow, "_run", run)
    args = dict(pi_host="pi-test", pi_user="labcraft", identity_file=None, launch_mode="water",
                production_repo=workflow.DEFAULT_PRODUCTION_REPO, development_repo=workflow.DEFAULT_DEVELOPMENT_REPO,
                shared_python=workflow.DEFAULT_SHARED_PYTHON, workflow_config=workflow.DEFAULT_WORKFLOW_CONFIG,
                operator="test", expected_commit=head, expected_production_head="b" * 40,
                water_reviewer="Test operator" if fault == "reviewer" else None,
                expected_production_branch="test", launch_timeout_seconds=300, water_status=status,
                remote_session_root="/elsewhere" if fault == "root" else workflow.DEFAULT_REMOTE_SESSION_ROOT,
                auto_close_seconds=1 if fault == "autoclose" else None)
    if fault:
        with pytest.raises(workflow.WorkflowError):
            workflow.launch_remote_app(**args)
    else:
        assert workflow.launch_remote_app(**args)["status"] == "passed"


@pytest.mark.parametrize("fault", [None, "configuration", "firmware", "store"])
def test_preserve_pi(monkeypatch, tmp_path, fault):
    status = ready()
    before, middle, after = (ready()["pi"] for _ in range(3))
    if fault == "configuration":
        middle["workflow_config"]["payload"]["machine_id"] = "another"
    if fault == "firmware":
        after["firmware_state"]["state_revision"] = 12345
    if fault == "store":
        after["development_machine_data"]["selected"]["development_tree_evidence"]["tree_sha256"] = "b"*64
    states = iter([before, middle, after])
    monkeypatch.setattr(workflow, "collect_local_state", lambda *_: status["local"])
    monkeypatch.setattr(workflow, "collect_remote_state", lambda **kw: next(states))
    monkeypatch.setattr(workflow, "configure_remote_runtime", lambda **kw: {})
    def launch(**kwargs):
        assert fault != "configuration" and kwargs["water_status"]["pi"] == middle
        return dict(status="passed", launch_mode="water")
    monkeypatch.setattr(workflow, "launch_remote_app", launch)
    code = workflow.main(["--action", "launch", "--pi-host", "pi-test", "--launch-mode", "water",
                          "--operator", "test", "--output-root", str(tmp_path)])
    assert code == (1 if fault else 0)


@pytest.mark.parametrize("fault", ["firmware", "config", "checkout", "source", "store", "timeout"])
def test_remote_recheck_and_cleanup(tmp_path, monkeypatch, fault):
    from unittest.mock import Mock
    from tools import pi_hil_session as hil, pi_water_sandbox as sandbox

    base = tmp_path / "data"
    work = base / "development-workflow"
    control = work / "hil-control"
    control.mkdir(parents=True)
    (control / "machine.lock").touch()
    directory = work / "sessions" / "trial"
    directory.mkdir(parents=True)
    monkeypatch.setattr(sandbox, "BASE", base)
    monkeypatch.setattr(sandbox, "WORK", work)
    monkeypatch.setattr(hil, "hil_control_root", lambda: control)
    status = ready()
    pi = status["pi"]
    root, source = base / "development" / "example", base / "machine-data"
    config = pi["workflow_config"]["payload"]
    selected = pi["development_machine_data"]["selected"]
    selected.update(path=str(root), source_machine_data_root=str(source))
    config["development_machine_data_root"] = str(root)
    pi["firmware_state"].update(valid=True, sha256="a" * 64, production_ready=True, role="released")
    request = dict(expected_commit=status["local"]["head"], water_status=status, auto_close_seconds=None,
                   timeout_seconds=60, operator="test")
    if fault == "firmware":
        pi["firmware_state"]["role"] = "development"
    if fault == "checkout":
        pi["development_worktree"]["detached"] = False
    if fault == "config":
        config = dict(config, machine_id="changed")
    if fault == "source":
        source = root
    if fault == "store":
        selected["store_id"] = "changed"
    w = Mock()
    w.file_sha256.return_value = "a" * 64
    w.relevant_processes.return_value = []
    w.load_runtime_config.return_value = config
    w.tree_inventory.return_value = dict(tree_sha256="digest")
    w.worktree_state.return_value = {}
    monkeypatch.setattr(sandbox.shutil, "which", lambda name: name)
    monkeypatch.setattr(Path, "read_text", lambda p: "MemAvailable: 9999999 kB")
    child = Mock(returncode=-2)
    child.communicate.side_effect = subprocess.TimeoutExpired("simulated", 60)
    start = Mock(return_value=child)
    monkeypatch.setattr(sandbox.subprocess, "Popen", start)
    if fault != "timeout":
        with pytest.raises(RuntimeError, match="unchanged"):
            sandbox.launch(w, request, directory, root, source, config, {}, {})
        start.assert_not_called()
        return
    with pytest.raises(subprocess.TimeoutExpired):
        sandbox.launch(w, request, directory, root, source, config, {}, {})
    assert start.call_args.kwargs["start_new_session"] is True
    w.stop_owned_group.assert_called_once_with(child)
    report = w.atomic_json.call_args.args[1]
    assert report["status"] == "failed" and report["after"] == report["before"]
    with hil.hil_machine_lock(control):
        hil.hil_require_idle(control)


@pytest.mark.parametrize("fault", [None, "missing", "foreign", "redirect", "empty"])
def test_local_water_display(monkeypatch, fault):
    from unittest.mock import Mock
    from tools import pi_water_sandbox as sandbox
    w = Mock()
    w.desktop_environment.return_value = {} if fault == "missing" else {"WAYLAND_DISPLAY": "wayland-0"}
    monkeypatch.setattr(os, "getuid", lambda: 1000, raising=False)
    monkeypatch.setattr(Path, "is_socket", lambda path: True)
    monkeypatch.setattr(Path, "stat", lambda path: Mock(st_uid=1001 if fault == "foreign" else 1000))
    if fault == "redirect":
        w.reject_link_ancestors.side_effect = RuntimeError("unsafe")
    if fault:
        with pytest.raises(RuntimeError):
            sandbox.panel_environment(w, "" if fault == "empty" else "Test operator")
    else:
        env = sandbox.panel_environment(w, "Test operator")
        assert env["QT_QPA_PLATFORM"] == "wayland" and "DISPLAY" not in env
        assert env["WAYLAND_DISPLAY"].endswith("wayland-0")
        assert sandbox.panel_environment(w, None) == {}


@pytest.mark.parametrize("mode,reviewer", [("offscreen", "user"), ("water", "simulated"), ("water", " ")])
def test_reject_incompatible_panel(mode, reviewer, monkeypatch):
    monkeypatch.setattr(workflow, "collect_remote_state", lambda **kw: pytest.fail("unexpected SSH"))
    assert workflow.main(["--action", "launch", "--launch-mode", mode, "--water-reviewer", reviewer,
                          "--pi-host", "pi-test"]) == 1
