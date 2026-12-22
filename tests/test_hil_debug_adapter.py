"""Exercise the exact bench lock trial without a serial open or a Pi."""
import base64
from contextlib import nullcontext
import json
from pathlib import PurePosixPath
import subprocess
import sys
from types import SimpleNamespace

import pytest

from test_hil_safe_pilot import firmware
from tools import hil_debug_adapter as debug


HEADER = "CP2102 /dev/ttyUSB0 48128"
COMMIT = "a" * 40
NODE = "/dev/ttyUSB0"


@pytest.mark.parametrize("uid,gid", [(1000, 410), (1000, 1000), (0, 410)])
def test_inventory_uses_the_readers_identity(monkeypatch, capsys, uid, gid):
    group = SimpleNamespace(getgrnam=lambda name: SimpleNamespace(gr_gid={"labcraft-hil": 410}[name]))
    monkeypatch.setitem(sys.modules, "grp", group)
    env = dict(node=NODE, device=48128, os=SimpleNamespace(geteuid=lambda: uid, getegid=lambda: gid))
    identity = debug.BENCH_ADAPTER.removeprefix(debug.ADAPTER)
    if (uid, gid) == (1000, 410):
        exec(identity, env)
        assert capsys.readouterr().out == HEADER + "\n"
    else:
        with pytest.raises(RuntimeError, match="identity"):
            exec(identity, env)


@pytest.mark.parametrize("header", ["CP2102 /dev/ttyAMA0 1", "CP2102 /dev/ttyUSB0 0",
                                    "CP2102 /dev/ttyUSB0 1\n", "CP2102 /dev/ttyUSB0 -k 1",
                                    "CP2102 /dev/ttyUSB1/../../other 1"])
def test_rejects_other_targets_before_sudo(monkeypatch, header):
    monkeypatch.setattr(debug, "_probe_command", lambda cmd: pytest.fail("unexpected command"))
    with pytest.raises(ValueError):
        debug.check_debug_holder(header)


@pytest.mark.parametrize("pid,code,out,err", [
    (None, 1, b"", b"Permission denied"), (None, 0, b"1", b"/dev/ttyUSB0:"),
    (None, 1, b" ", b""), (None, 2, b"", b""),
    (25, 0, b" 25  26", b"/dev/ttyUSB0:"), (25, 0, b"26", b"/dev/ttyUSB0:"),
    (25, 0, b"25", b"/dev/ttyUSB0: warning"), (25, 0, b"25", b"/dev/ttyUSB1:"),
    (25, 1, b"", b""),
])
def test_holder_scan_refuses_partial_or_conflicting_results(monkeypatch, pid, code, out, err):
    monkeypatch.setattr(debug, "_probe_command", lambda cmd: subprocess.CompletedProcess(cmd, code, out, err))
    with pytest.raises(ValueError, match="holder check failed"):
        debug.check_debug_holder(HEADER, reader_pid=pid)


@pytest.mark.parametrize("error", [FileNotFoundError(), subprocess.TimeoutExpired("fuser", 3)])
def test_probe_cannot_block_or_fall_back(monkeypatch, error):
    def run(command, **options):
        assert options == dict(stdin=subprocess.DEVNULL, capture_output=True, timeout=3)
        raise error
    monkeypatch.setattr(subprocess, "run", run)
    with pytest.raises(ValueError, match="unavailable"):
        debug.check_debug_holder(HEADER)


@pytest.mark.parametrize("fault", [None, "staged", "denied", "busy", "changed", "wrong-group",
                                   "wrong-checkout", "wrong-image", "wrong-parent", "conflict"])
@pytest.mark.parametrize("scope", ["INHIBITED", "C01", "C02", "C03", "C04", "D12", "D03"])
def test_inhibited_lock_trial_rehearses_reader_without_open(monkeypatch, capsys, fault, scope):
    env = {"__name__": "offline"}
    exec(firmware.REMOTE_FIRMWARE_ROUNDTRIP, env)
    events = []
    parent = "b" * 40 if fault != "staged" else None
    stage = parent or COMMIT
    family = "C01" if scope in ("C02", "C03", "C04", "D12", "D03") else scope
    artifact = "firmware/artifacts/LabCraft_firmware.bin"

    def git(repo, action, *args):
        assert str(repo) == env["PRINT_CHECKOUT"]
        revision = args[-1]
        if action == "rev-list":
            return revision + " " + (parent if revision != stage else "c" * 40)
        if action == "merge-base":
            assert args[0] == env[family + "_SOURCE"]
            return args[0]
        if action == "tag":
            return ""
        assert action == "diff"
        if "--no-renames" in args:
            return artifact if revision == stage else "tools/hil_pilot_contract.py"
        return ""

    def read(repo, spec):
        if spec.endswith(":" + artifact):
            assert spec.startswith(COMMIT)
            return b"wrong" if fault == "wrong-image" else b"image"
        assert spec.endswith(":tools/hil_pilot_contract.py")
        pin = "None" if spec.startswith(stage) or fault == "wrong-parent" else f'"{parent}"'
        return f"\n{scope}_PARENT = {pin}\n".encode()

    def probe(cmd):
        if cmd[0] == "/usr/bin/sudo":
            events.append("holder")
            assert cmd == ["/usr/bin/sudo", "-n", "/usr/bin/fuser", NODE]
            if fault == "busy":
                return subprocess.CompletedProcess(cmd, 0, b"  32", b"/dev/ttyUSB0:")
            error = b"Cannot stat /proc/123/fd/1: Permission denied" if fault == "denied" else b""
            return subprocess.CompletedProcess(cmd, 1, b"", error)
        assert cmd == ["/usr/bin/setpriv", "--no-new-privs", "--", env["PRINT_PYTHON"],
                       "-I", "-B", "-u", "-c", debug.BENCH_ADAPTER]
        compile(cmd[-1], "<inventory>", "exec")
        assert all(name not in cmd[-1] for name in ("os.open(", "sudo", "fuser", "termios"))
        swapped = fault == "changed" and "holder" in events
        events.append("inventory")
        if fault == "wrong-group":
            return subprocess.CompletedProcess(cmd, 1, b"", b"Wrong CP2102 observer identity")
        return subprocess.CompletedProcess(cmd, 0, ((HEADER + ("1" if swapped else "")) + "\n").encode(), b"")

    for key in ("INHIBITED", "C01", "C02", "C03", "C04", "D12", "D03"):
        env[key + "_PARENT"] = parent if key == scope else None
    if fault == "conflict":
        env["C01_PARENT" if scope == "C02" else "C02_PARENT"] = parent
    env[family + "_IMAGE"] = env["sha_bytes"](b"image")
    if family == "C01":
        env["C02_PRIOR_BUILD"] = env["EXIT_REVIEW_BUILD"] = env["C01_IMAGE"], env["C01_STAMP"]
        if scope in ("C03", "C04", "D12", "D03"):
            env["D03_PRIOR"] = dict(env["D03_PRIOR"], image=env["C01_IMAGE"])
            env["D12_PRIOR"] = dict(env["D12_PRIOR"], image=env["C01_IMAGE"])
            env["C04_PRIOR"] = dict(env["C04_PRIOR"], image=env["C01_IMAGE"])
            env["C03_PRIOR"] = dict(env["C03_PRIOR"], image=env["C01_IMAGE"])
    env.update(Path=PurePosixPath,
               git_text=git, git_bytes=read, hil_control_root=lambda: None, hil_machine_lock=lambda root: nullcontext(),
               hil_require_idle=lambda root: events.append("idle"), _probe_command=probe,
               bench_control=lambda request, action: events.append(action) or {"action": action},
               worktree_state=lambda path: dict(head="d" * 40 if fault == "wrong-checkout" else COMMIT,
                                                branch=None, status=[]))
    req = dict(action="pilot-lock-status", bench_mode=True, inhibited_observer_commit=COMMIT)
    monkeypatch.setattr(sys, "argv", ["-", base64.urlsafe_b64encode(json.dumps(req).encode()).decode()])
    env["main"]()
    result = json.loads(capsys.readouterr().out)
    assert result["exit"] == {"action": "leave"}
    if fault in (None, "staged"):
        assert debug.verify_debug_probe(result, COMMIT) == HEADER
        with pytest.raises(ValueError):
            debug.verify_debug_probe(result, "d" * 40)
        assert events[3:-1] == ["inventory", "holder", "inventory"]
    else:
        with pytest.raises(ValueError, match="CP2102 preflight refused"):
            debug.verify_debug_probe(result, COMMIT)
        if fault in ("wrong-checkout", "wrong-image", "wrong-parent", "conflict"):
            assert "inventory" not in events
    assert events[:3] == ["idle", "enter", "status"] and events[-1] == "leave"


@pytest.mark.parametrize("case", ["other", "pair", "missing", "error", "dirty"])
@pytest.mark.parametrize("scope", ["INHIBITED", "C01", "V4"])
def test_windows_lock_trial_requests_and_requires_proof(monkeypatch, tmp_path, case, scope):
    monkeypatch.setattr(firmware.pilot_contract, scope + "_IMAGE", firmware._sha256_bytes(b"pressure"))
    monkeypatch.setattr(firmware, "_git_bytes", lambda repo, path: b"other" if case == "other" else b"pressure")
    monkeypatch.setattr(firmware, "_git_text", lambda repo, action, *args:
                        COMMIT if action == "rev-parse" else "M unsafe" if case == "dirty" else "")
    sent = []

    def transport(*, request, **options):
        sent.append(request)
        result = {"exit": {"result": {"restored": True}}}
        if case == "other":
            assert "inhibited_observer_commit" not in request
        else:
            assert request["inhibited_observer_commit"] == COMMIT
            if case == "pair":
                result["inhibited_observer"] = dict(commit=COMMIT, adapter=HEADER)
            if case == "error":
                result["inhibited_observer"] = dict(commit=COMMIT, error="busy")
        return result

    monkeypatch.setattr(firmware, "run_remote_roundtrip", transport)
    code = firmware.main(["--action", "pilot-lock-status", "--pi-host", "offline.invalid",
                          "--bench-mode", "--operator", "offline", "--output-root", str(tmp_path)])
    assert code == (0 if case in ("pair", "other") else 1)
    assert len(sent) == (0 if case == "dirty" else 1)
