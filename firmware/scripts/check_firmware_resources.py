"""Offline regression screen for the CubeIDE Debug/Production ARM build.

Count fixed prologues along linked direct calls, including newlib. Indirect
calls other than the named RTOS timer callbacks, variable-sized frames,
recursion, newlib assertion termination and instruction timing need separate
review. Mutually exclusive paths such as integer and floating point printf
may overestimate usage.
"""
from __future__ import annotations

import argparse
import hashlib
import re
from collections import defaultdict
from functools import cache
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
# CM4F hardware frame + port.c saved registers + possible FP frames and alignment.
CONTEXT = 4 * (8 + 9 + 18 + 16 + 1)
TASKS = {
    "MotorInit": "StartDefaultTask", "Heartbeat": "HeartbeatTask",
    "Pressure": "_ZN14PressureSensor9taskEntryEPv",
    "PRNT": "_ZN7Printer9taskEntryEPv", "PReg": "_ZN17PressureRegulator9taskEntryEPv",
    "Status": "_ZN4Comm15statusTaskEntryEPv", "Wdog": "Watchdog_Task",
    "LED": "_ZN13LEDController9taskEntryEPv", "LEDFade": "_ZN8LEDStrip13fadeTaskEntryEPv",
    "Orch": "_ZN12Orchestrator10_taskEntryEPv", "FlashMon": "_ZN12Orchestrator15_flashTaskEntryEPv",
    **{f"Home{axis}": "_ZN12Orchestrator14_homeTaskEntryEPv" for axis in "XYZ"},
    **{f"HomePR_{port}": "_ZN12Orchestrator17_regHomeTaskEntryEPv" for port in "PR"},
    "Idle": "prvIdleTask", "Timers": "prvTimerTask",
}
DISPATCH = {"prvProcessExpiredTimer", "prvProcessReceivedCommands", "prvSwitchTimerLists"}


def allocations(core):
    """Read FreeRTOS stack depths in words from the production declarations."""
    source = "\n".join(p.read_text(encoding="utf-8") for p in (core / "Src").glob("*.c*")
                       if p.suffix in {".c", ".cpp"})
    source = re.sub(r"//[^\n]*|/\*.*?\*/", "", source, flags=re.S)
    config = (core / "Inc/FreeRTOSConfig.h").read_text(encoding="utf-8")
    homes = (core / "Inc/Orchestrator.h").read_text(encoding="utf-8")
    sizes = dict(re.findall(r"(\w*HOME_STACK_WORDS)\s*=\s*(\d+)", homes))
    words = {}
    direct = re.findall(r'xTaskCreate(?:Static)?\(\s*\w+,\s*"(\w+)",\s*(\w+),', source)
    cmsis = re.findall(r"osThreadDef\(\s*(\w+),[^)]+,\s*(\d+)\)", source)
    for name, size in direct + cmsis:
        words[name] = int(sizes.get(size, size))
    declarations = re.findall(r"\b(?:xTaskCreate(?:Static)?|osThreadDef)\s*\(", source)
    if len(words) != len(declarations):
        raise ValueError("Review duplicate or unrecognized task declarations")
    words["Idle"] = int(re.search(r"StackType_t xIdleStack\[(\d+)\]", source)[1])
    printer = int(re.search(r"StackType_t printerStack\[(\d+)\]", source)[1])
    if words["PRNT"] != printer:
        raise ValueError("Printer task depth differs from static storage")
    words["Timers"] = int(re.search(r"configTIMER_TASK_STACK_DEPTH\s+(\d+)", config)[1])
    if words.keys() != TASKS.keys():
        raise ValueError(f"Review changed task inventory: {words.keys() ^ TASKS.keys()}")
    return {name: count * 4 for name, count in words.items()}


def parse_listing(listing, image):
    """Check instruction bytes against the candidate and index by address."""
    symbols, frames, calls = {}, defaultdict(int), defaultdict(set)
    header = re.compile(r"^([0-9a-f]+) <(\S+)>:$")
    insn = re.compile(r"^\s*([0-9a-f]+):\t([0-9a-f]{4}(?: [0-9a-f]{4})?)\s+\t(\S+)\s*(.*)")
    entry = None
    for line in listing.splitlines():
        if match := header.match(line):
            entry = int(match[1], 16)
            symbols[entry] = match[2]
            index = 0
            continue
        if entry is None or not (match := insn.match(line)):
            continue
        address, words, op, arg = match.groups()
        offset = int(address, 16) - 0x08000000
        raw = b"".join(int(word, 16).to_bytes(2, "little") for word in words.split())
        if image[offset:offset + len(raw)] != raw:
            raise ValueError(f"Listing differs from binary at {address}")
        if op in {"bl", "blx", "b.w", "b.n"} and "<" in arg:
            calls[entry].add(int(arg.split()[0], 16))
        # Debug GCC emits fixed pushes/subtractions at entry. Allow split
        # prologues and the argument save area of variadic functions.
        if index < 20:
            if op.startswith("push") or (op.startswith("stmdb") and "sp!" in arg):
                frames[entry] += 4 * (arg.split("{")[-1].count(",") + 1)
            elif op.startswith("str") and (delta := re.search(r"\[sp, #-(\d+)\]!", arg)):
                frames[entry] += int(delta[1])
            elif op == "vpush":
                bank, first, last = re.fullmatch(r"\{([ds])(\d+)(?:-[ds](\d+))?\}", arg.strip()).groups()
                frames[entry] += (8 if bank == "d" else 4) * (1 + int(last or first) - int(first))
            elif op.startswith("sub") and arg.startswith("sp,") and "#" in arg:
                frames[entry] += int(arg.split("#")[1].split()[0], 0)
        index += 1
    callbacks = {a for a, n in symbols.items() if n.endswith("EP15tmrTimerControl")
                 or n in ("vEventGroupSetBitsCallback", "vEventGroupClearBitsCallback")}
    for address, name in symbols.items():
        if name in DISPATCH:
            calls[address].update(callbacks)
    return symbols, frames, calls


def estimate(symbols, frames, calls, roots):
    # Do not recursively expand a failed newlib assertion printing another
    # failed assertion via dtoa. Retain the FreeRTOS crash-handler paths.
    @cache
    def walk(node, remaining):
        children = () if symbols[node] == "__assert_func" else calls.get(node, ())
        options = [walk(child, remaining - 1) for child in children
                   if remaining and child in symbols and child != node]
        cost, path = max(options, default=(0, ()))
        return frames.get(node, 0) + cost, (symbols[node], *path)

    by_name = {name: address for address, name in symbols.items()}
    result = {}
    for task, name in roots.items():
        address = by_name[name]
        if not frames.get(address) or not calls.get(address):
            raise ValueError(f"Missing task prologue or calls for {task}")
        result[task] = walk(address, 32)
        if len(result[task][1]) == 33:
            raise ValueError(f"Review recursion or excessive depth for {task}")
    return result


def check_main_stack(link_map: str, image: bytes) -> int:
    """Check GNU ld placement and the F446 Debug _sbrk literal pool."""
    def unique(pattern):
        matches = re.findall(pattern, link_map, re.MULTILINE)
        if len(matches) != 1:
            raise ValueError(f"Missing or ambiguous linked stack evidence for {pattern}")
        return matches[0]

    def address(expression):
        return int(unique(r"^\s*(0x[\da-f]+)\s+" + re.escape(expression) + r"(?:\s|$)"), 16)

    top = address("_estack =")
    size = address("_Min_Stack_Size =")
    start = address(". = (. + _Min_Heap_Size)")
    end = address(". = (. + _Min_Stack_Size)")
    if size < 2048:
        raise ValueError(f"Linked main stack reservation {size} B is below 2048 B")
    if top != 0x20020000 or int.from_bytes(image[:4], "little") != top:
        raise ValueError("Initial MSP differs from the F446 RAM limit")
    if end - start != size or not 0x20000000 <= start < end <= top:
        raise ValueError("Linked stack placement disagrees with the reservation or exceeds RAM")

    # The current Debug build loads adjacent _estack and _Min_Stack_Size
    # words. Reject a stale map or changed code generation pending review.
    addr, length = unique(r"^[ \t]+\.text\._sbrk\s+(0x[\da-f]+)\s+(0x[\da-f]+)\s")
    offset = int(addr, 16) - 0x08000000
    stop = offset + int(length, 16)
    literals = image[:4] + size.to_bytes(4, "little")
    if not 0 <= offset < stop <= len(image) or image[offset:stop].count(literals) != 1:
        raise ValueError("Review linked _sbrk stack constants and map against the binary")
    return size


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--paths", action="store_true", help="show estimated deepest calls")
    parser.add_argument("--main-stack-only", type=Path, metavar="BIN",
                        help="check a Debug binary and its adjacent linker map before copying")
    args = parser.parse_args()
    if args.main_stack_only:
        binary = args.main_stack_only
        link_map = binary.with_suffix(".map").read_text(encoding="utf-8", errors="replace")
        size = check_main_stack(link_map, binary.read_bytes())
        print(f"Linked main stack reservation {size} B, _sbrk ceiling 0x{0x20020000 - size:08x}")
        return 0
    build = ROOT / "Debug/LabCraft_firmware"
    image = build.with_suffix(".bin").read_bytes()
    if image != (ROOT / "artifacts/LabCraft_firmware.bin").read_bytes():
        raise ValueError("Debug and tracked Production images differ")
    listing = build.with_suffix(".list").read_text(encoding="utf-8", errors="replace")
    symbols, frames, calls = parse_listing(listing, image)
    if not DISPATCH.issubset(symbols.values()) or sum(
            n.endswith("EP15tmrTimerControl") for n in symbols.values()) != 5:
        raise ValueError("Review changed timer callback inventory")
    limits = allocations(ROOT / "Core")
    sections = dict(re.findall(r"(?m)^\s*\d+\s+(\.\S+)\s+([0-9a-f]+)\s+2[0-9a-f]{7}\s", listing))
    ram = sum(int(sections[n], 16) for n in (".data", ".bss", ".noinit", "._user_heap_stack"))
    print(f"Production SHA-256 {hashlib.sha256(image).hexdigest()}")
    print(f"Flash {len(image)}/{384*1024} B, linked RAM including reservations {ram}/{128*1024} B")
    print(f"Static estimates in bytes with {CONTEXT} B reserved for context.")
    print("Excludes unmodeled indirect calls, dynamic frames and newlib assertion termination.")
    failed = len(image) > 384*1024 or ram > 128*1024
    print("Task          Calls  Allocated  After context")
    for name, (usage, path) in estimate(symbols, frames, calls, TASKS).items():
        margin = limits[name] - usage - CONTEXT
        print(f"{name:12} {usage:6} {limits[name]:10} {margin:14}")
        if args.paths or margin <= 0:
            print("  " + " -> ".join(path))
        failed |= margin <= 0
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
