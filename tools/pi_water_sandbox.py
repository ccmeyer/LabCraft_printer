"""Pi side of the Water-only no-hardware launch. Imported after exact checkout preflight."""

import json
import os
from pathlib import Path
import re
import shutil
import subprocess
from uuid import UUID

BASE = Path("/home/labcraft/.local/share/LabCraft/LabCraft Printer")
WORK = BASE / "development-workflow"
DEV = Path("/home/labcraft/LabCraft_printer-dev")
PYTHON = Path("/home/labcraft/LabCraft_printer/env/bin/python")
CONFIG = Path("/home/labcraft/.config/LabCraft/development_workflow.json")


def check(condition, reason):
    if not condition:
        raise RuntimeError(reason)


def validate(status, config, root, source, head, raw_sha):
    pi, local = status["pi"], status["local"]
    data = pi["development_machine_data"]
    selected = data["selected"]
    checkout = pi["development_worktree"]
    state = pi["firmware_state"]
    check(status["action"] == "status" and not status["blockers"]
          and local["head"] == checkout["head"] == head and local["clean"] is True
          and local["head_reachable_from_upstream"] is True
          and all(checkout[k] is True for k in ("detached", "registered", "clean"))
          and pi["workflow_config"]["valid"] is True and pi["workflow_config"]["payload"] == config
          and selected["valid"] is True and data["selection_source"] == "configured"
          and selected["machine_id"] == config["machine_id"] == "LC-001"
          and selected["store_id"] == config["development_store_id"]
          and selected["path"] == config["development_machine_data_root"] == str(root)
          and root.parent == BASE / "development" and source == BASE / "machine-data"
          and selected["source_machine_data_root"] == str(source)
          and state["valid"] is True and state["production_ready"] is True
          and state["role"] == "released" and state["sha256"] == raw_sha,
          "Water requires unchanged configured development data and released firmware")
    return selected


def command(root, output, trace):
    return [
        "strace", "-f", "-qq", "-e", "trace=%file,ioctl,process", "-o", str(trace), "--",
        "bwrap", "--unshare-all", "--die-with-parent", "--ro-bind", "/", "/",
        "--dev", "/dev", "--proc", "/proc", "--tmpfs", "/tmp",
        "--dir", "/tmp/runtime", "--chmod", "0700", "/tmp/runtime",
        "--ro-bind", str(root), "/tmp/water-input", "--tmpfs", str(root),
        "--bind", str(output), "/tmp/water-output", "--chdir", str(DEV),
        "--", str(PYTHON), "-I", "-B", str(DEV / "tools/run_water_rehearsal.py"),
    ]


def forbidden(path):
    pattern = re.compile(r"/dev/(?:serial|tty(?:ama|s|usb|acm)|gpio|video|media|v4l|i2c-|bus/usb|spidev|hidraw)"
                         r"|/sys/class/(?:gpio|video4linux)|dfu-util", re.I)
    with path.open(encoding="utf8", errors="replace") as stream:
        return sorted({match.group().lower() for line in stream for match in pattern.finditer(line)})


def panel_environment(w, reviewer):
    if reviewer is None:
        return {}
    check(isinstance(reviewer, str) and reviewer.strip() == reviewer and reviewer.isprintable()
          and reviewer and reviewer.casefold() != "simulated", "Missing Water reviewer")
    desktop = w.desktop_environment()
    name = desktop.get("WAYLAND_DISPLAY", "")
    check(re.fullmatch(r"wayland-\d+", name), "Water review needs an active local Wayland display")
    socket = Path("/run/user") / str(os.getuid()) / name
    w.reject_link_ancestors(socket)
    check(socket.is_socket() and socket.stat().st_uid == os.getuid(), "Wrong Water review display")
    # The Wayland socket is visible through the read-only host mount.
    # Do not bind the desktop runtime directory, share networking or fall back to X11.
    return dict(WAYLAND_DISPLAY=str(socket), QT_QPA_PLATFORM="wayland", QT_QUICK_BACKEND="software")


def verify(result, head, selected, *, reviewer=None):
    check(result.get("reviewer") == reviewer, "Wrong Water reviewer")
    check(result["transport"] == "simulated-reader-v2" and result["simulated_restore"] is True
          and re.fullmatch("[0-9a-f]{64}", result["recording_sha256"])
          and result["history_jobs"] == ["idle", "busy", "repeat", "cancel", "refresh"],
          "Expected the feedback-driven Water rehearsal")
    check(result["commit"] == head and result["store"] == selected["store_id"]
          and result["machine"] == selected["machine_uuid"]
          and result["copy_sha256"] == selected["development_tree_evidence"]["tree_sha256"]
          and result["physical_qualification"] is False and result["recovery"] == "recovery-required"
          and result["decisions"] == ["fixture", "open", "loaded", "withdrawn"]
          and result["credits"] == [[well, 10] for well in ("A1", "B1", "C1", "D1")]
          and result["lookups"] == 5 and UUID(result["completed"]) != UUID(result["interrupted"])
          and len({result[k] for k in ("owner", "worker", "interrupted_worker")}) == 3,
          "Missing Water rehearsal evidence")


def launch(w, request, directory, root, source, config, production_before, development_before):
    """w supplies the same inventory and owned-process cleanup used by ordinary Launch."""
    from tools.pi_hil_session import hil_control_root, hil_machine_lock, hil_require_idle

    state = WORK / "firmware-state.json"
    head = request["expected_commit"]
    status = dict(request["water_status"])
    reviewer = request.get("water_reviewer")
    display = panel_environment(w, reviewer)
    status["water_reviewer"] = reviewer
    evidence = directory / "water.json"
    log, trace = directory / "application.log", directory / "system-calls.log"
    output = directory / "simulation"
    for path in (root, source, state, CONFIG, directory):
        w.reject_link_ancestors(path)
    check(directory.parent == WORK / "sessions" and not request["auto_close_seconds"]
          and shutil.which("strace") and shutil.which("bwrap"), "Water requires the fixed offscreen sandbox")
    selected = validate(status, config, root, source, head, w.file_sha256(state))
    check(hil_control_root() == WORK / "hil-control"
          and (hil_control_root() / "machine.lock").is_file(), "No current Pi session lock")
    memory = int(re.search(r"^MemAvailable:\s+(\d+)", Path("/proc/meminfo").read_text(), re.M)[1]) * 1024
    check(memory > selected["development_tree_evidence"]["total_size"] + 1536 * 1024**2,
          "Insufficient memory for the isolated Water copy")

    def inventory():
        hil_require_idle(hil_control_root())
        return dict(production=w.worktree_state(PYTHON.parents[2]), development=w.worktree_state(DEV),
                    packages=w.environment_inventory(PYTHON), firmware=w.file_sha256(state),
                    config=w.file_sha256(CONFIG), source=w.tree_inventory(source)["tree_sha256"],
                    store=w.tree_inventory(root)["tree_sha256"], processes=w.relevant_processes())

    with hil_machine_lock(hil_control_root(), shared=True):
        before = inventory()
        check(before["production"] == production_before and before["development"] == development_before
              and not before["processes"] and before["firmware"] == status["pi"]["firmware_state"]["sha256"]
              and w.load_runtime_config(CONFIG) == config, "Pi changed before Water launch")
        output.mkdir(mode=0o700)
        report = dict(schema_name="labcraft.water_rehearsal", schema_version=2, status="failed", before=before,
                      started=w.utc_now(), launch_mode="water", operator=request["operator"], cleanup=[])
        try:
            env = dict(PATH="/usr/bin:/bin", HOME="/home/labcraft", LANG="C.UTF-8", QT_QPA_PLATFORM="offscreen",
                       XDG_CONFIG_HOME="/tmp/config", XDG_CACHE_HOME="/tmp/cache", XDG_DATA_HOME="/tmp/data",
                       XDG_RUNTIME_DIR="/tmp/runtime", TMPDIR="/tmp", OPENBLAS_NUM_THREADS="1")
            env.update(display)
            with log.open("xb") as stream:
                process = subprocess.Popen(command(root, output, trace), cwd=DEV, stdin=subprocess.PIPE,
                                           env=env, stdout=stream, stderr=subprocess.STDOUT, start_new_session=True)
                report["supervisor"] = process.pid
                try:
                    process.communicate(json.dumps(status).encode(), timeout=request["timeout_seconds"])
                finally:
                    report["cleanup"] = w.stop_owned_group(process)
                    report["exit_code"] = process.returncode
            report["forbidden_hardware_matches"] = forbidden(trace)
            check(process.returncode == 0 and not report["forbidden_hardware_matches"],
                  "Worker failure or device access")
            result = json.loads((output / "result.json").read_bytes())
            verify(result, head, selected, reviewer=reviewer)
            check(w.file_sha256(output / "route/attended.json") == result["recording_sha256"],
                  "Water recording changed after replay")
            report["water"] = result
            report["sha256"] = {str(p.relative_to(directory)): w.file_sha256(p) for p in (
                log, trace, output / "result.json", output / "route/attended.json", output / "route/attended.sqlite",
                output / "interrupted/interrupted.sqlite")}
        finally:
            report["finished"] = w.utc_now()
            try:
                report["after"] = inventory()
                check(before == report["after"], "Pi changed during Water rehearsal")
                if "sha256" in report:
                    report["status"] = "passed"
            finally:
                w.atomic_json(evidence, report)
    return dict(status=report["status"], launch_mode="water", report_path=str(evidence),
                report_sha256=w.file_sha256(evidence), water=result, forbidden_hardware_matches=[],
                exit_code=0, development_data_changed_paths=[])
