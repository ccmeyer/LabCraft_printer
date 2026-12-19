"""Small synthetic ARM listings keep the offline screen testable without CubeIDE."""
import pytest

from firmware.scripts import check_firmware_resources as resources


LISTING = """08000000 <prvProcessExpiredTimer>:
 8000000:\tb580      \tpush\t{r7, lr}
 8000002:\tb082      \tsub\tsp, #8
 8000004:\t4798      \tblx\tr3
08000006 <_ZN7Gripper20pumpOffTimerCallbackEP15tmrTimerControl>:
 8000006:\te92d 4080 \tstmdb\tsp!, {r7, lr}
 800000a:\tf000 f801 \tbl\t8000010 <logger>
08000010 <logger>:
 8000010:\tb40e      \tpush\t{r1, r2, r3}
 8000012:\tb580      \tpush\t{r7, lr}
 8000014:\tf5ad 7d09 \tsub.w\tsp, sp, #548
"""
IMAGE = bytes.fromhex("80b582b098472de9804000f001f800000eb480b5adf5097d")


def test_includes_timer_callers_and_variadic_argument_save():
    graph = resources.parse_listing(LISTING, IMAGE)
    size, path = resources.estimate(*graph, {"Timers": "prvProcessExpiredTimer"})["Timers"]
    assert size == 16 + 8 + 568
    assert len(path) == 3
    assert size + resources.CONTEXT > 768


def test_stale_listing_is_rejected():
    with pytest.raises(ValueError, match="differs"):
        resources.parse_listing(LISTING, IMAGE[:-1])


def test_preindexed_and_floating_point_saves():
    listing = """08000000 <helper>:
 8000000:\tf84d ed08 \tstr.w\tlr, [sp, #-8]!
 8000004:\ted2d 8b04 \tvpush\t{d8-d9}
"""
    _, frames, _ = resources.parse_listing(listing, bytes.fromhex("4df808ed2ded048b"))
    assert frames[0x08000000] == 24


def test_missing_task_code_is_rejected():
    graph = resources.parse_listing(LISTING, IMAGE)
    with pytest.raises(ValueError, match="Missing task"):
        resources.estimate(*graph, {"Bad": "logger"})


def test_task_inventory_and_static_storage(tmp_path):
    src = tmp_path / "Src"
    inc = tmp_path / "Inc"
    src.mkdir()
    inc.mkdir()
    for folder, pattern in ((src, "*.c*"), (inc, "*.h")):
        for path in (resources.ROOT / "Core" / folder.name).glob(pattern):
            (folder / path.name).write_bytes(path.read_bytes())
    sizes = resources.allocations(tmp_path)
    assert sizes["PRNT"] == 1536
    assert sizes["Timers"] == 1024
    assert sizes["PReg"] == 4096
    assert sizes["Heartbeat"] == 768
    heartbeat = src / "Heartbeat.c"
    original = heartbeat.read_bytes()
    heartbeat.write_bytes(original + b"\nosThreadDef(Unknown, fn, normal, 0, DEPTH);")
    with pytest.raises(ValueError, match="declarations"):
        resources.allocations(tmp_path)
    heartbeat.write_bytes(original)
    printer = src / "Printer.cpp"
    printer.write_bytes(printer.read_bytes().replace(b"printerStack[384]", b"printerStack[128]"))
    with pytest.raises(ValueError, match="storage"):
        resources.allocations(tmp_path)


def test_different_production_binary_is_rejected_before_analysis(tmp_path, monkeypatch):
    monkeypatch.setattr(resources, "ROOT", tmp_path)
    monkeypatch.setattr("sys.argv", ["check_firmware_resources.py"])
    for name in ("Debug", "artifacts"):
        (tmp_path / name).mkdir()
        (tmp_path / name / "LabCraft_firmware.bin").write_bytes(name.encode())
    with pytest.raises(ValueError, match="images differ"):
        resources.main()


@pytest.mark.parametrize("margin, expected", [(-4, 1), (0, 1), (4, 0)])
def test_gate_requires_space_after_context(tmp_path, monkeypatch, margin, expected):
    monkeypatch.setattr(resources, "ROOT", tmp_path)
    monkeypatch.setattr("sys.argv", ["check_firmware_resources.py"])
    monkeypatch.setattr(resources, "TASKS", {"Timers": "prvProcessExpiredTimer"})
    budget = 16 + 8 + 568 + resources.CONTEXT + margin
    monkeypatch.setattr(resources, "allocations", lambda _: {"Timers": budget})
    for name in ("Debug", "artifacts"):
        (tmp_path / name).mkdir()
        (tmp_path / name / "LabCraft_firmware.bin").write_bytes(IMAGE)
    extra = ["prvProcessReceivedCommands", "prvSwitchTimerLists",
             *(f"cb{i}EP15tmrTimerControl" for i in range(4))]
    listing = LISTING + "".join(f"080000{32 + i * 2:02x} <{sym}>:\n" for i, sym in enumerate(extra))
    for i, section in enumerate((".data", ".bss", ".noinit", "._user_heap_stack")):
        listing += f"{i} {section} 00000008 20000000 \n"
    (tmp_path / "Debug/LabCraft_firmware.list").write_text(listing, encoding="utf-8")
    assert resources.main() == expected
