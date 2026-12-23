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


@pytest.mark.parametrize("fault", [None, "artifact", "helper", "source", "firmware", "tag", "extra",
                                   "conflict", "checkout", "request", "reservation", "node", "boot", "busy"])
def test_water_trial(monkeypatch, capsys, fault):
    """Exercise the actual embedded inventory code. No subprocess or device open."""
    env = {"__name__": "offline"}
    exec(firmware.REMOTE_FIRMWARE_ROUNDTRIP, env)
    image = b"v5 Dec 21 2026 18:37:59\x00"
    helper_bytes = b"fixture"
    helper_hash = env["sha_bytes"](helper_bytes)
    image_hash = env["sha_bytes"](image)
    artifact = "firmware/artifacts/LabCraft_firmware.bin"
    events = []

    def git(repo, cmd, *args):
        if cmd == "diff":
            if "--no-renames" in args:
                return "extra" if fault == "extra" else artifact
            if args[1] == env["EXIT_REVIEW_SOURCE"] and args[-1] == "FreeRTOS-interface":
                return "FreeRTOS-interface/Controller.py"
            return "changed" if fault == ("source" if args[-1] == "FreeRTOS-interface" else "firmware") else ""
        if cmd == "rev-list":
            return COMMIT + " " + "b"*40
        if cmd == "merge-base":
            return args[0]
        assert cmd == "tag"
        return "release" if fault == "tag" else ""

    def read(repo, path):
        if path == COMMIT + ":" + artifact:
            return b"bad" if fault == "artifact" else image
        assert path == COMMIT + ":tools/lc001_bench.py"
        return b"changed" if fault == "helper" else helper_bytes

    def control(request, action):
        events.append(action)
        if action == "uart-idle":
            if fault == "busy":
                raise RuntimeError("UART busy")
            return dict(result=dict(idle=True, boot_id="new" if fault == "boot" else "boot",
                                    reservation="other" if fault == "reservation" else "lease",
                                    node=[1, True if fault == "node" else 2, 3], port="/dev/ttyAMA0"))
        assert action in ("enter", "status", "leave")
        return dict(result=dict(boot_id="boot", restored=action == "leave",
                                released_state_sha256=env["D04_PRIOR"]["state"]))

    env.update(git_text=git, git_bytes=read, hil_control_root=lambda: None, hil_machine_lock=lambda root: nullcontext(),
               hil_require_idle=lambda root: events.append("idle"), bench_control=control,
               worktree_state=lambda path: dict(head="x"*40 if fault == "checkout" else COMMIT, branch=None, status=[]),
               water_prior_inventory=lambda boot: env["D04_PRIOR"]["report"],
               probe_debug_adapter=lambda python: events.append("inventory") or HEADER,
               Path=PurePosixPath, D04_HELPER_SHA256=helper_hash, d03_image_ready=lambda: True,
               C01_IMAGE=image_hash, EXIT_REVIEW_BUILD=(image_hash, "Dec 21 2026 18:37:59"),
               D03_PARENT="b"*40 if fault == "conflict" else None)
    req = dict(action="pilot-lock-status", bench_mode=True, inhibited_observer_commit=COMMIT,
               bench_sha256="changed" if fault == "request" else helper_hash, windows_transaction_id="lease")
    monkeypatch.setattr(sys, "argv", ["-", base64.urlsafe_b64encode(json.dumps(req).encode()).decode()])
    env["main"]()
    result = json.loads(capsys.readouterr().out)
    assert events[:3] == ["idle", "enter", "status"] and events[-1] == "leave"
    if fault:
        with pytest.raises(ValueError, match="refused"):
            debug.verify_debug_probe(result, COMMIT)
        if fault in ("artifact", "helper", "source", "firmware", "tag", "extra", "conflict", "checkout"):
            assert events[3:] == ["leave"]
        return
    assert events[3:] == ["inventory", "uart-idle", "leave"]
    assert debug.verify_debug_probe(result, COMMIT) == HEADER
    expected = dict(stage=COMMIT, base="b"*40, recorder=image_hash, helper=helper_hash,
                    app=env["D04_APP_SOURCE"], firmware=env["EXIT_REVIEW_SOURCE"], admitted=False)
    firmware.pilot_contract.check_water_trial(result, expected, "lease")
    for row, key, value in [(result["inhibited_observer"]["water_stage"], "admitted", True),
                            (result["water_uart"]["result"], "reservation", "wrong"),
                            (result["contention"]["result"], "boot_id", "new"),
                            (result, "water_prior", "stale"),
                            (result["exit"]["result"], "released_state_sha256", "changed"),
                            (result["exit"]["result"], "restored", False)]:
        old = row[key]
        row[key] = value
        with pytest.raises(ValueError):
            firmware.pilot_contract.check_water_trial(result, expected, "lease")
        row[key] = old


@pytest.mark.parametrize("fault", [None, "prior", "helper", "uart", "role", "exit", "stage"])
def test_windows_water_lock_evidence(tmp_path, monkeypatch, capsys, fault):
    contract = firmware.pilot_contract
    review = dict(stage=COMMIT, helper=firmware._sha256_bytes(b"helper"), admitted=False)
    monkeypatch.setattr(firmware, "_git_bytes", lambda repo, path: b"helper" if path.endswith(".py") else b"test")
    monkeypatch.setattr(firmware, "_git_text", lambda repo, cmd, *args: COMMIT if cmd == "rev-parse" else "")
    monkeypatch.setattr(contract, "monitored_images", lambda: (firmware._sha256_bytes(b"test"),))
    monkeypatch.setattr(contract, "water_lock_review", lambda *args: review)

    def transport(*, request, **kwargs):
        assert request["inhibited_observer_commit"] == COMMIT and request["bench_sha256"] == review["helper"]
        data = dict(entry=dict(result=dict(boot_id="boot")), contention=dict(result=dict(boot_id="boot")),
                    exit=dict(result=dict(restored=True, released_state_sha256=contract.D04_PRIOR["state"])),
                    inhibited_observer=dict(commit=COMMIT, adapter=HEADER, water_stage=review.copy()),
                    water_prior=contract.D04_PRIOR["report"],
                    water_uart=dict(result=dict(boot_id="boot", reservation=request["windows_transaction_id"],
                                                port=contract.LC001_UART, idle=True, node=[1, 2, 3])))
        if fault == "prior":
            del data["water_prior"]
        elif fault == "helper":
            data["inhibited_observer"]["water_stage"]["helper"] = "wrong"
        elif fault == "uart":
            data["water_uart"]["result"]["idle"] = False
        elif fault == "role":
            data["exit"]["result"]["released_state_sha256"] = "wrong"
        elif fault == "exit":
            data["exit"]["result"]["restored"] = False
        elif fault == "stage":
            del data["inhibited_observer"]["water_stage"]
        return data

    monkeypatch.setattr(firmware, "run_remote_roundtrip", transport)
    rc = firmware.main(["--action", "pilot-lock-status", "--pi-host", "offline.invalid",
                        "--bench-mode", "--operator", "test", "--output-root", str(tmp_path)])
    assert rc == int(fault is not None)
    assert ("failed" in capsys.readouterr().err) == bool(fault)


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
