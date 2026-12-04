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
