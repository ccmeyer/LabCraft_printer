"""Simulated Water rehearsal. This script runs inside the fixed development sandbox."""

from contextlib import closing
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import sqlite3
import sys
from types import ModuleType

REPO = Path(__file__).resolve().parents[1]


def deny(*args, **kwargs):
    raise RuntimeError("No physical factory in the Water rehearsal")


def isolate():
    # Spawn imports this file again before unpickling the Qt worker.
    if not __debug__ or not sys.flags.isolated or not sys.dont_write_bytecode:
        raise RuntimeError("Expected an isolated, unoptimized interpreter")
    sys.path[:0] = [str(REPO), str(REPO / "FreeRTOS-interface"), str(REPO / "tests")]
    for name in ("serial", "serial.tools", "serial.tools.list_ports", "dfu_update", "dfu_update_worker",
                 "picamera2", "gpiod", "RPi", "gpiozero", "smbus", "smbus2"):
        if name in sys.modules:
            raise RuntimeError(f"Unexpected early import of {name}")
        sys.modules[name] = None
    # Legacy modules bind factory names at import. Never load the device libraries.
    serial = sys.modules["serial"] = ModuleType("serial")
    serial.Serial, serial.SerialException = deny, OSError
    serial.tools = sys.modules["serial.tools"] = ModuleType("serial.tools")
    ports = serial.tools.list_ports = sys.modules["serial.tools.list_ports"] = ModuleType("serial.tools.list_ports")
    ports.comports = deny
    dfu = sys.modules["dfu_update"] = ModuleType("dfu_update")
    dfu.reset_board = dfu.update_firmware = deny
    worker = sys.modules["dfu_update_worker"] = ModuleType("dfu_update_worker")
    worker.DfuUpdateWorker = deny


def copy_store(source, root, expected):
    if not root.is_dir() or any(root.iterdir()) or source == root or not expected["valid"]:
        raise ValueError("Expected empty private development mount")
    rows = []
    for path in sorted(source.rglob("*")):
        if path.is_symlink() or not (path.is_file() or path.is_dir()):
            raise ValueError("Unsafe development data")
        relative = path.relative_to(source)
        target = root / relative
        if path.is_dir():
            target.mkdir()
            continue
        with path.open("rb") as stream, target.open("xb") as output:
            shutil.copyfileobj(stream, output)
        with target.open("rb") as stream:
            from hashlib import file_digest
            digest = file_digest(stream, "sha256").hexdigest()
        rows.append(dict(relative_path=relative.as_posix(), size=target.stat().st_size, raw_sha256=digest))
    raw = json.dumps(rows, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
    if len(rows) != expected["file_count"] or sha256(raw).hexdigest() != expected["tree_sha256"]:
        raise ValueError("Development copy differs from Status")


def review(prompt):
    """Exercise a Qt response with a scripted click. Never accept a physical operator."""
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QMessageBox
    from tools.qualification.hil import batch, d04_confirmations
    checks = d04_confirmations.CHECKS[prompt["stage"]]
    if prompt["operator"] != "simulated" or prompt["checks"] != list(checks):
        raise ValueError("Unknown simulated decision")
    dialog = QMessageBox()
    dialog.setWindowTitle("Simulation only")
    dialog.setText("\n".join(checks))
    dialog.setStandardButtons(QMessageBox.Yes | QMessageBox.Cancel)
    dialog.setDefaultButton(QMessageBox.Cancel)
    QTimer.singleShot(0, dialog.button(QMessageBox.Yes).click)
    if dialog.exec() != QMessageBox.Yes:
        return None
    return dict(challenge=batch.digest(prompt), operator="simulated", checks=dict.fromkeys(checks, True))


def rehearse(status, output):
    from PySide6.QtWidgets import QApplication
    from tests.fakes.pressure_exit import IMAGE
    from tools.hil_pilot_contract import pilot_build_stamp
    from tools.qualification.hil import exit_evidence, d04_channel, d04_confirmations
    from test_hil_d04_process import exercise_worker

    qt = QApplication.instance() or QApplication([])
    qt.setQuitOnLastWindowClosed(False)
    reviewer = status.get("water_reviewer")
    if reviewer is not None:
        from tools.qualification.hil.d04_operator import Panel
        if not qt.platformName().startswith("wayland"):
            raise RuntimeError("Missing Pi operator screen")
        confirm = Panel(reviewer)
        # Only the parent displays prompts. Do not expose the display to the
        # spawned Qt worker or the separate scripted worker-loss control.
        os.environ.pop("WAYLAND_DISPLAY", None)
        os.environ["QT_QPA_PLATFORM"] = "offscreen"
    else:
        confirm = review
    exit_evidence.BUILD = sha256(IMAGE).hexdigest(), pilot_build_stamp(IMAGE)
    run = output / "route"
    run.mkdir()
    journal, (owner, worker, state) = exercise_worker(status, {"image": IMAGE}, run, False, confirm)
    recording = json.loads((run / "attended.json").read_bytes(), object_hook=d04_channel._decode)
    if recording["grant"].get("reviewer") != reviewer:
        raise ValueError("Wrong Water reviewer")
    events = recording["events"]
    credits = [[row["value"][0], row["value"][2]] for row in events if row["kind"] == "credit"]
    lookups = sum(row["kind"] == "lookup" for row in events)
    with closing(sqlite3.connect((run / "attended.sqlite").as_uri() + "?mode=ro", uri=True)) as db:
        stages = [s for s, in db.execute("SELECT stage FROM d04_confirmation_v1 WHERE decision IS NOT NULL ORDER BY rowid")]
    if (stages != list(d04_confirmations.CHECKS) or credits != [[well, 10] for well in ("A1", "B1", "C1", "D1")]
            or lookups != 5 or recording["journal"] != journal or recording["report"]["physical_qualification"]
            or owner != os.getpid() or state != "complete" or worker == owner):
        raise ValueError("Water replay failed")
    crash = output / "interrupted"
    crash.mkdir()
    stopped, (_, lost, _) = exercise_worker(status, {"image": IMAGE}, crash, True, review)
    if stopped["state"] != "recovery-required" or stopped["session_id"] == journal["session_id"]:
        raise ValueError("Missing independent interrupted session")
    return dict(owner=owner, worker=worker, interrupted_worker=lost, decisions=stages, credits=credits, reviewer=reviewer,
                lookups=lookups, completed=journal["session_id"], interrupted=stopped["session_id"],
                recovery=stopped["state"], physical_qualification=False)


def main():
    # No command-line paths. Both the copy and the crash marker die with the namespace.
    status = json.loads(sys.stdin.buffer.read())
    platform = "wayland" if status.get("water_reviewer") is not None else "offscreen"
    if sys.platform != "linux" or os.environ.get("QT_QPA_PLATFORM") != platform:
        raise RuntimeError("Expected a matching Water sandbox display")
    selected = status["pi"]["development_machine_data"]["selected"]
    destination = Path(selected["path"])
    source = Path("/tmp/water-input")
    mounts = {}
    for line in Path("/proc/self/mountinfo").read_text().splitlines():
        fields = line.split()
        mounts[Path(fields[4].replace("\\040", " "))] = (fields[5].split(","), fields[fields.index("-") + 1])
    if ("ro" not in mounts[Path("/")][0] or "ro" not in mounts[source][0]
            or mounts[destination][1] != "tmpfs" or mounts[Path("/dev")][1] != "tmpfs"
            or mounts[Path("/tmp")][1] != "tmpfs" or os.stat(source).st_dev == os.stat(destination).st_dev):
        raise RuntimeError("Missing private development mount")
    copy_store(source, destination, selected["development_tree_evidence"])
    result = rehearse(status, Path("/tmp/water-output"))
    result.update(commit=status["local"]["head"], store=selected["store_id"],
                  machine=selected["machine_uuid"], copy_sha256=selected["development_tree_evidence"]["tree_sha256"])
    with Path("/tmp/water-output/result.json").open("x", encoding="utf8") as out:
        json.dump(result, out, allow_nan=False)


if __name__ in {"__main__", "__mp_main__"}:
    isolate()
if __name__ == "__main__":
    main()
