"""Pi composition for one Water item. No CLI, hardware grant or simulation fallback."""
from contextlib import contextmanager
from functools import partial
import multiprocessing
import os
from pathlib import Path
import stat
import sys

from tools import hil_pilot_contract as contract, pi_water_sandbox as sandbox
from . import d04_channel, d04_monitored as water, d05_history
from .batch import digest, require


def status_binding(status):
    """Only the fields consumed by the launcher travel in the candidate grant."""
    def fields(row, *keys):
        return {k: row[k] for k in keys}
    require(status["action"] == "status" and status["blockers"] == [], "Blocked Water preflight")
    local, pi = status["local"], status["pi"]
    data = pi["development_machine_data"]
    selected = fields(data["selected"], "valid", "machine_id", "machine_uuid", "store_id", "path",
                      "source_machine_data_root")
    return dict(action=status["action"], blockers=status["blockers"],
                local=fields(local, "head", "clean", "head_reachable_from_upstream"),
                pi=dict(development_worktree=fields(pi["development_worktree"], "head", "detached",
                                                    "clean", "registered"),
                        workflow_config=fields(pi["workflow_config"], "valid", "payload"),
                        firmware_state=fields(pi["firmware_state"], "valid", "production_ready", "role", "sha256"),
                        development_machine_data=dict(selected=selected, selection_source=data["selection_source"])))


def check_status(request, config, released, folder):
    status = request["d04"]["status"]
    root = Path(config["development_machine_data_root"])
    require(status["action"] == "status" and status["blockers"] == []
            and request["port"] == contract.LC001_UART and request["bench_mode"] is True
            and request["development_repo"] == str(sandbox.DEV)
            and request["shared_python"] == str(sandbox.PYTHON)
            and request["workflow_config"] == str(sandbox.CONFIG)
            and request["firmware_state_path"] == str(sandbox.WORK / "firmware-state.json")
            and folder == sandbox.WORK / "firmware-sessions" / request["windows_transaction_id"]
            and folder == folder.resolve(strict=True) and root == root.resolve(strict=True),
            "Unexpected Water pilot paths or preflight")
    selected = sandbox.validate(status, config, root, sandbox.BASE / "machine-data",
                                request["expected_commit"], released.sha256)
    require(selected["machine_uuid"] == request["machine_uuid"] == contract.LC001_MACHINE_UUID,
            "Different Water machine")
    return dict(data_root=str(root), store_id=selected["store_id"], state_path=request["firmware_state_path"],
                machine_id="LC-001")


class IdleUART:
    """Use the root helper under the original reservation. Never open the port to test availability."""
    def __init__(self, owner, request, control):
        self.owner, self.request, self.control = owner, request, control
        self.observations = []

    def __call__(self):
        water.approved(self.owner, self.request)
        result = self.control(self.request, "uart-idle")["result"]
        previous = self.observations[0]["node"] if self.observations else None
        node = contract.check_water_uart(result, self.owner.id, self.owner.boot, previous)
        self.observations.append(dict(node=node, at=self.owner.clock(), boot=self.owner.boot))
        return True


def _identity(info):
    require(stat.S_ISCHR(info.st_mode), "Water requires the command UART")
    return [info.st_dev, info.st_ino, info.st_rdev]


def _serial(installation, node, port, baud, **settings):
    # Called only inside the worker's authorized open transaction.
    water.authority(installation.request)
    require(port == contract.LC001_UART and baud == 115200
            and settings == dict(timeout=.1, write_timeout=.25, exclusive=True)
            and _identity(Path(port).lstat()) == node, "Wrong Water serial transport")
    import serial
    raw = serial.Serial(port, baud, **settings)
    try:
        require(_identity(os.fstat(raw.fileno())) == node == _identity(Path(port).lstat()),
                "Water UART changed during open")
        return raw
    except BaseException:
        raw.close()
        raise


def _worker(pipe, status, target, installation, *, node):
    with pipe:
        water.authority(installation.request)
        require(status == installation.request["d04"]["status"] and sys.executable == contract.PRINT_PYTHON
                and sys.flags.isolated and sys.dont_write_bytecode
                and os.environ.get("QT_QPA_PLATFORM") == "offscreen"
                and not any(k in os.environ for k in ("WAYLAND_DISPLAY", "DISPLAY", "LABCRAFT_DFU_PERMIT")),
                "Wrong Water worker environment")
        water.child(pipe, status, target, installation, serial_factory=partial(_serial, installation, node),
                    history=d05_history.prepare(target.parent))


def _display(pipe, name, session, folder, screen):
    # Keep Qt, its platform plugins and the application parser out of the
    # process that must unmount the protected checkout containing the venv.
    with pipe:
        os.environ.update(XDG_RUNTIME_DIR=str(screen.parent), WAYLAND_DISPLAY=str(screen), QT_QPA_PLATFORM="wayland",
                          XDG_CACHE_HOME=str(folder / "cache"), XDG_CONFIG_HOME=str(folder / "config"),
                          XDG_DATA_HOME=str(folder / "data"), OPENBLAS_NUM_THREADS="1")
        from PySide6.QtWidgets import QApplication
        from .d04_operator import Panel
        qt = QApplication([])
        qt.setQuitOnLastWindowClosed(False)
        require(qt.platformName().startswith("wayland"), "Missing Water display")
        _serve_panel(pipe, Panel.attending(name, session))


def _serve_panel(pipe, panel):
    def connected():
        require(not pipe.poll(), "Lost Water owner or overlapping request")

    d04_channel.send(pipe, "ready", [panel.reviewer, panel.session])
    while True:
        try:
            prompt = d04_channel.receive(pipe, "question", None, limit=16 * 1024 * 1024)
        except EOFError:
            return
        if "recording" in prompt:
            recording = d04_channel.recording(*prompt["recording"])
            analysis = water.d04_session.review_application(*recording)
            reply = dict(recording=water.d04_attended._recording_digest(recording), analysis=analysis)
        elif "stage" in prompt:
            reply = panel.review(prompt, connected)
        else:
            reply = panel.inspect(prompt, connected)
        d04_channel.send(pipe, "answer", reply)


class Desktop:
    """Independent of the device worker. No grant, serial handle or SQLite connection."""

    def __init__(self, process, pipe, reviewer):
        self.process, self.pipe, self.reviewer = process, pipe, reviewer

    def check(self):
        require(self.process.is_alive() and not self.pipe.poll(), "Water desktop lost or unexpected response")

    def review(self, prompt, monitor):
        return d04_channel.ask(self.pipe, prompt, service=monitor)

    inspect = review

    def review_application(self, *recording):
        reply = d04_channel.ask(self.pipe, dict(recording=recording))
        require(reply["recording"] == water.d04_attended._recording_digest(recording),
                "Different Water replay input")
        return reply["analysis"]


@contextmanager
def _desktop(name, session, target, *args):
    ctx = multiprocessing.get_context("spawn")
    parent, child = ctx.Pipe()
    process = ctx.Process(target=target, args=(child, name, session, *args))
    desktop = Desktop(process, parent, name)
    try:
        process.start()
        child.close()
        require(d04_channel.receive(parent, "ready", 30) == [name, session], "Wrong Water desktop")
        yield desktop
    finally:
        child.close()
        water.retire_worker(desktop)


def _panel(owner, request, folder):
    water.approved(owner, request)
    require(sys.platform == "linux" and sys.executable == contract.PRINT_PYTHON
            and sys.flags.isolated and sys.dont_write_bytecode and os.getuid() == 1000
            and "LABCRAFT_DFU_PERMIT" not in os.environ, "Unexpected Water owner environment")
    runtime = Path("/run/user/1000")
    screens = [p for p in runtime.glob("wayland-*") if p.is_socket()]
    require(len(screens) == 1, "Need one local Water display")
    screen, = screens
    require(screen.resolve(strict=True) == screen and screen.stat().st_uid == os.getuid()
            and screen.name.removeprefix("wayland-").isdigit(), "Wrong Water desktop")
    for key in ("DISPLAY", "QT_PLUGIN_PATH", "QT_QPA_PLATFORM_PLUGIN_PATH"):
        os.environ.pop(key, None)
    os.environ.pop("WAYLAND_DISPLAY", None)
    os.environ.update(QT_QPA_PLATFORM="offscreen", OPENBLAS_NUM_THREADS="1")
    return _desktop(request["operator"], owner.id, _display, folder, screen)


class Pilot:
    """The firmware owner retains download, close, attendance and protected postflight."""
    def __init__(self, owner, request, folder, control):
        water.approved(owner, request)
        self.owner, self.request, self.folder = owner, request, folder
        self.idle = IdleUART(owner, request, control)
        self.receipt = None
        self.result = dict(status="failed")
        self.started = False

    def dispatch(self, config, image, released, continuity, install, collect):
        require(not self.started, "Spent Water launcher")
        self.started = True
        context = check_status(self.request, config, released, self.folder)
        with _panel(self.owner, self.request, self.folder) as panel:
            def ready():
                panel.check()
                return self.idle()

            ready()
            entry = partial(_worker, node=self.idle.observations[0]["node"])
            bench = water.PilotBench(image, released, context, self.request["d04"]["status"], panel,
                                     continuity, install, collect, ready, entry)
            self.receipt = water.exercise(self.owner, self.request, self.folder, bench, self.result)

    def before_restore(self):
        require(self.result.get("clearance", "clear") == "clear", "Missing Water return")
        self.idle()

    def postflight(self, state):
        require(self.started and state.role == "released" and state.payload["flash_transaction_id"] == self.owner.id
                and self.result.get("clearance", "clear") == "clear", "Unresolved Water recovery")
        self.idle()
        if "entry" in self.result:
            water.verify_restoration(self.owner, self.result, self.receipt, state)
        else:
            require(self.receipt is None and self.result["status"] == "failed"
                    and not self.owner.conn.execute("SELECT 1 FROM inhibited_work_v1 WHERE session=?",
                                                    (self.owner.id,)).fetchone(),
                    "Missing Water entry evidence")
        self.result["postflight"] = dict(released=state.sha256, uart_idle=True)

    def evidence(self):
        # Keep the original grant only in memory. Reports contain its digest
        # and the inputs needed for replay excluding the operator sentence.
        data = dict(self.result, uart=list(self.idle.observations), flash_count=0)
        if "entry" in data:
            data["prior_run_id"] = data["entry"]["run"]
        if "work_grant" in data:
            grant = data["work_grant"]
            public = dict(grant["request"])
            public.pop("attended_confirmation", None)
            data["work_grant"] = dict(grant, request=public)
            data["grant_sha256"] = digest(contract.candidate_grant(grant["request"], 1))
        return data
