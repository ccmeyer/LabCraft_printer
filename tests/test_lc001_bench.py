import json
import stat
from types import SimpleNamespace

import pytest

from tools import lc001_bench as bench


@pytest.mark.parametrize("mode,uid,gid,allowed", [
    (stat.S_IFCHR | 0o660, 0, 991, True), (stat.S_IFREG | 0o660, 0, 991, False),
    (stat.S_IFCHR | 0o666, 0, 991, False), (stat.S_IFCHR | 0o660, 1000, 991, False),
    (stat.S_IFCHR | 0o660, 0, 46, False),
])
def test_only_dedicated_device_credential_is_admitted(mode, uid, gid, allowed):
    assert bench.node_policy(SimpleNamespace(st_mode=mode, st_uid=uid, st_gid=gid), 991) is allowed


@pytest.mark.parametrize("fault", [None, "holder", "error", "incomplete", "replaced", "owner", "mount"])
def test_command_uart_inventory(tmp_path, monkeypatch, fault):
    active = tmp_path / "active"
    active.write_text(json.dumps(dict(reservation="lease")))
    monkeypatch.setattr(bench, "ACTIVE", active)
    monkeypatch.setattr(bench, "owner_view", lambda: fault != "mount")
    monkeypatch.setattr(bench, "boot", lambda: "boot")
    monkeypatch.setattr(bench, "group_id", lambda: 991)
    monkeypatch.setattr(bench, "verify_node", lambda path, gid: None)
    before = SimpleNamespace(st_dev=1, st_ino=11, st_rdev=22, st_mode=stat.S_IFCHR | 0o660, st_uid=0, st_gid=991)
    uart = SimpleNamespace(lstat=lambda: before)
    monkeypatch.setattr(bench, "UART", uart)
    probes = []

    def fuser(program, node, *, check):
        assert program == "fuser" and node is uart and check is False
        probes.append(node)
        if fault == "replaced":
            before.st_ino += 1
        return SimpleNamespace(returncode={"holder": 0, "error": 2}.get(fault, 1),
                               stdout="235" if fault == "holder" else "",
                               stderr="access denied" if fault == "incomplete" else "")

    monkeypatch.setattr(bench, "call", fuser)
    if fault:
        with pytest.raises(RuntimeError):
            bench.uart_idle("other" if fault == "owner" else "lease")
    else:
        assert bench.uart_idle("lease") == dict(boot_id="boot", reservation="lease",
                                                port=str(uart), node=[1, 11, 22], idle=True)
    assert len(probes) == int(fault not in ("mount", "owner"))


def test_usb_path_is_derived_from_numeric_kernel_fields(tmp_path):
    (tmp_path / "busnum").write_text("3")
    (tmp_path / "devnum").write_text("21")
    assert bench.rom_node(tmp_path).as_posix() == "/dev/bus/usb/003/021"
    (tmp_path / "devnum").write_text("../1")
    with pytest.raises(RuntimeError, match="numbers"):
        bench.rom_node(tmp_path)


def test_wrong_session_cannot_reopen_access(tmp_path, monkeypatch):
    marker = tmp_path / "active"
    marker.write_text(json.dumps({"reservation": "owner", "devices": {}}))
    monkeypatch.setattr(bench, "ACTIVE", marker)
    with pytest.raises(RuntimeError, match="Different bench reservation"):
        bench.leave("someone-else")
    assert marker.exists()


def test_overlay_root_keeps_protected_checkout_ownership_and_mode(monkeypatch):
    operations = []
    upper = SimpleNamespace(chmod=lambda mode: operations.append(mode))
    monkeypatch.setattr(bench.os, "chown", lambda p, uid, gid: operations.append((uid, gid)), raising=False)
    bench.prepare_upper(upper, SimpleNamespace(st_uid=1000, st_gid=1000, st_mode=stat.S_IFDIR | 0o755))
    assert operations == [(1000, 1000), 0o755]


@pytest.mark.parametrize("seat,active,allowed", [("seat0", "", False), (bench.SEAT, "", True),
                                                  (bench.SEAT, "c1", False)])
def test_queued_acl_requires_an_unoccupied_bench_seat(monkeypatch, seat, active, allowed):
    def call(*args):
        output = (f"ID_SEAT={seat}\nCURRENT_TAGS=:seat:" if "property" in args else
                  bench.SEAT if "list-seats" in args else active)
        return SimpleNamespace(stdout=output)
    monkeypatch.setattr(bench, "call", call)
    if allowed:
        bench.verify_seat(bench.CHIP)
    else:
        with pytest.raises(RuntimeError):
            bench.verify_seat(bench.CHIP)


@pytest.mark.parametrize("code,out,err,expected", [
    (0, "    143  900", "/dev/gpiochip0: F\n/dev/ttyAMA0:\n", ("143", "900", "/dev/gpiochip0", "/dev/ttyAMA0")),
    (1, "", "Cannot stat /proc/666/fd/9: Permission denied", ("permission_denied=True", "pids=[]")),
    (0, " ".join(map(str, range(1, 31))), "/dev/gpiochip0: Permission denied",
     ("pid_count=30", "15, 16]", "permission_denied=True")),
    (1, "junk", "", ("pids=[]", "stdout_chars=4")),
    (2, "", "bad scan", ("pids=[]", "stderr_chars=8")),
    (0, "", "/dev/gpiomem4:", ("/dev/gpiomem4", "pids=[]")),
])
def test_failed_holder_scan_preserves_first_result_without_raw_output(monkeypatch, code, out, err, expected):
    seen = []

    def scan(*args, check):
        seen.append(args)
        assert not check
        return SimpleNamespace(returncode=code, stdout=out, stderr=err)
    monkeypatch.setattr(bench, "call", scan)
    monkeypatch.setattr(bench, "rom_entries", lambda: [])
    with pytest.raises(RuntimeError) as failure:
        bench.check_holders()
    assert seen == [("fuser", *bench.NODES)]
    text = str(failure.value)
    assert f"exit={code}" in text and all(field in text for field in expected)
    assert "/proc/" not in text and "bad scan" not in text and "junk" not in text


def test_clean_scan_still_checks_both_gpio_lines(monkeypatch):
    monkeypatch.setattr(bench, "rom_entries", lambda: [])
    monkeypatch.setattr(bench, "call", lambda *a, **kw: SimpleNamespace(returncode=1, stdout="", stderr=""))
    monkeypatch.setattr(bench, "Path", lambda p: SimpleNamespace(read_text=lambda: " (GPIO23)\n (GPIO24) in use\n"))
    with pytest.raises(RuntimeError, match="GPIO24"):
        bench.check_holders()
