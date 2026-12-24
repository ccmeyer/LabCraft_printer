"""Simulated D04 lifecycle. All files and transports are disposable."""

from copy import deepcopy
from dataclasses import asdict, replace
from hashlib import sha256
import json
from shutil import copytree

import pytest

import Machine_FreeRTOS as mcu
from CalibrationMemoryStore import CalibrationMemoryStore
from tests.fakes.hil_batch import safe_result
from tools import pi_hil_session as hil
from tools.qualification.hil import batch, batch_evidence, d04_simulation, exit_evidence
from tools.qualification.hil.batch import require

from hil_rack import machine, rack_run
from hil_water import WaterPeer
from test_hil_d04_geometry import inputs, profile
from test_hil_four_wells import image, workload
from tools.qualification.hil import d04_geometry, d04_session, d05_history


@pytest.fixture(scope="module")
def water_history(tmp_path_factory):
    return d05_history.prepare(tmp_path_factory.mktemp("water-history"))


@pytest.fixture
def peer(rack_run, profile, tmp_path, water_history):
    # Summaries refer to the original recordings by absolute path. Every scan
    # validates them again. Refresh publishes only to this case's private copy.
    source, stream = water_history
    root = copytree(source.root_dir, tmp_path / "CalibrationMemory")
    history = CalibrationMemoryStore(root_dir=root), deepcopy(stream)
    return WaterPeer(rack_run, profile, d04_geometry.review(*inputs()), tmp_path, history=history)


class Bench:
    """Test-only fixture. No permission of any kind is requested or issued."""

    def __init__(self, image, geometry, fault=None):
        self.image = image["image"]
        self.geometry = geometry
        self.fault = fault
        self.boot = 74
        self.calls = []
        self.app = None
        self.contact = True

    def preflight(self, grant):
        self.calls.append("preflight")
        require(grant["geometry"] == asdict(self.geometry) and self.fault != "fixture",
                "Wrong fixture or store")

    def options(self):
        self.calls.append("samples")
        block = bytes([0 if self.fault == "watchdog" else 32, 170]) + bytes(14)
        return dict(samples=[block.hex()] * 2, sha256=sha256(block).hexdigest(), wdg_sw=block[0] >> 5)

    def install(self):
        self.calls.append("install")
        self.boot += 1
        if self.fault == "install":
            raise KeyboardInterrupt("Interrupted simulated install")
        raw = safe_result(11, self.boot, "simulated-install", exit_evidence.BUILD[1])
        if self.fault == "entry":
            raw["aborted"] = True
        return dict(boot=self.boot, entry=raw)

    def watch(self, boot):
        require(boot == self.boot and self.contact, "Lost recorder, boot or operator contact")

    def exercise(self, watch):
        self.calls.append("app")
        return self.app(watch)

    def capture(self):
        self.calls.append("closing")
        hello = self.peer.capture.hello
        closing = safe_result(12, self.boot, "simulated-install", exit_evidence.BUILD[1])
        if self.fault == "closing":
            closing["watchdog"] = True
        ids = (11, hello, 12)
        sent = self.peer.sent if self.fault != "recorder" else (1, 1)
        return closing, dict(image=self.image, runs=ids, boot=self.boot, data=workload(sent, ids=ids))

    def quiesce(self, reason):
        self.calls.append("quiesce")
        peer = getattr(self, "peer", None)
        if peer and reason:
            peer.link.quiesce(reason)

    def safe_to_reset(self):
        peer = getattr(self, "peer", None)
        return not peer or not (peer.capture.uncertain or peer.run.pending.exists())

    def restore(self):
        self.calls.append("restore")
        if self.fault == "restore":
            raise KeyboardInterrupt("Interrupted simulated restoration")
        self.boot += 1
        raw = safe_result(13, self.boot, "simulated-restore", batch_evidence.RELEASE_STAMP)
        if self.fault == "release-safe":
            raw["results"].pop()
        return dict(release=batch.RELEASE, safe=raw)

    def postflight(self, grant):
        self.calls.append("postflight")
        require(self.fault != "postflight" and self.geometry.store_id == grant["geometry"]["store_id"],
                "Protected state changed")


def run_session(bench, peer, qtbot, factory):
    clock = [1.0]
    trial = d04_simulation.Rehearsal(bench.geometry, clock=lambda: clock[0])
    bench.peer = peer
    peer.fault = bench.fault

    def app(watch):
        def observe():
            if peer.capture.uncertain:
                if peer.fault == "reserve":
                    clock[0] = 1 + batch.MAXIMUM - batch.RECOVERY
                if peer.fault == "paused-close" and len(peer.run.credits) == 2 and peer.run.mm.paused:
                    hil.hil_request_close(trial.folder, trial.grant["session"])
                if peer.fault == "boot":
                    bench.boot += 1
            watch()
        peer.capture.watch = observe
        try:
            return peer.exercise(qtbot, factory)
        except Exception as exc:
            # Qt and the command sender may already have handled the refusal.
            # Keep the first collector reason, even if the queue then stalls.
            if peer.capture.collector.failure:
                raise ValueError(peer.capture.collector.failure) from exc
            raise

    bench.app = app
    return trial, trial.run(bench)


def encode(value):
    return dict(hex=value.hex()) if isinstance(value, bytes) else asdict(value)


@pytest.mark.parametrize("rack_run", [inputs()[0]], indirect=True)
def test_lifecycle(peer, qtbot, experiment_model_factory, image, tmp_path):
    bench = Bench(image, peer.capture.collector.geometry)
    trial, journal = run_session(bench, peer, qtbot, experiment_model_factory)
    assert journal["state"] == "closed" and journal["report"]["status"] == "passed", journal["report"]["stop"]
    assert [r["stage"] for r in journal["requests"]] == ["candidate", "restore"]
    assert bench.calls == ["preflight", "samples", "install", "app", "closing", "quiesce", "restore", "postflight"]
    route, events, reopened, pressure = trial.recording
    report = trial.analysis
    assert tuple(peer.sent) == report["session_sent"]
    assert peer.sent[0] == peer.sent[1] >= 94
    assert all(n == m + 49 for n, m in zip(peer.sent, report["printing"]["sent"]))
    assert not report["admitted"] and not report["physical_qualification"] and not report["coverage"]["qualified"]
    assert peer.drops == 40 and len(peer.run.credits) == 4
    assert not peer.run.pending.exists()
    assert all(row["state"] == "complete" for row in journal["requests"])
    assert report["startup_commands"] == 10 and report["shutdown_commands"] == 6
    assert [w["sequence"] for w in report["printing"]["wells"]] == [26, 28, 31, 33]
    assert len(peer.port.writes) == 55
    assert [e.value for e in events if e.kind == "confirmed"] == ["OPEN"]
    assert tuple(e.value for e in events if e.kind == "settled") == tuple(
        s.name for s in d04_session.START + d04_session.END)
    peer.run.inventory(False)
    (tmp_path / "water-session.json").write_text(json.dumps(dict(
        journal=journal, grant=trial.grant, route=route, events=events, reopened=reopened,
        pressure=pressure, report=report), default=encode), encoding="utf8")

    def refuse(bad_events=events, *, record=journal["report"], perf=pressure):
        with pytest.raises((ValueError, RuntimeError)):
            d04_simulation.verify(trial.grant, record, (route, bad_events, reopened, perf))

    for kind in ("hello", "confirmed", "water", "shutdown", "settled"):
        refuse([e for e in events if e.kind != kind])
    refuse(events[:-2])
    # A durable confirmation cannot be moved ahead of the OPEN acknowledgment.
    early = [e for e in events if e.kind != "confirmed"]
    first = next(i for i, e in enumerate(early) if e.kind == "write" and e.value[0][2] == mcu.CMD_MAP["OPEN_GRIPPER"])
    early.insert(first+1, replace(next(e for e in events if e.kind == "confirmed"), at=early[first].at))
    refuse(early)
    for k in ("boot", "session", "binding"):
        refuse(record=dict(journal["report"], **{k: 0}))
    refuse(perf=dict(pressure, data=workload(report["printing"]["sent"], ids=pressure["runs"])))
    for i in (0, -1):
        write = [j for j, e in enumerate(events) if e.kind == "write"][i]
        e = events[write]
        refuse([*events[:write], replace(e, value=(e.value[0][:-1], *e.value[1:])), *events[write+1:]])
    hil.hil_require_idle(trial.folder)


@pytest.mark.parametrize("fault", ["fixture", "watchdog", "install", "entry", "restore", "release-safe", "postflight"])
def test_owner_refuses_or_recovers(image, fault):
    geometry = d04_geometry.review(*inputs())
    trial = d04_simulation.Rehearsal(geometry)
    bench = Bench(image, geometry, fault)
    if fault in ("restore", "release-safe", "postflight"):
        def fail(watch):
            raise ValueError("No app")
        bench.app = fail
    journal = trial.run(bench)
    blocked = fault in ("restore", "release-safe", "postflight")
    assert journal["report"]["status"] == "failed" and not trial.analysis
    assert journal["state"] == ("recovery-required" if blocked else "closed")
    assert bench.calls.count("restore") == int(fault != "fixture")
    if fault in ("fixture", "watchdog"):
        assert "install" not in bench.calls
    if blocked:
        assert journal["report"]["stop"].endswith("No app")
        with pytest.raises(hil.HilMachineBusy):
            hil.hil_require_idle(trial.folder)
    else:
        assert "app" not in bench.calls
        hil.hil_require_idle(trial.folder)


@pytest.fixture
def interrupt(image, qtbot, experiment_model_factory):
    """Run one fault through the normal session and check its recovery boundary."""
    def check(peer, fault, reason, *, review):
        bench = Bench(image, peer.capture.collector.geometry, fault)
        trial, journal = run_session(bench, peer, qtbot, experiment_model_factory)
        report = journal["report"]
        assert report["status"] == "failed" and not trial.analysis
        assert reason in report["stop"]
        assert bench.calls.count("app") == 1 and not peer.port.is_open
        if review:
            assert journal["state"] == "recovery-required"
            assert "restore" not in bench.calls and report["clearance"] == "unconfirmed"
            with pytest.raises(hil.HilMachineBusy):
                hil.hil_require_idle(trial.folder)
        else:
            assert journal["state"] == "closed"
            assert report["recovery"]["verified"] and bench.calls.count("restore") == 1
        writes = list(peer.port.writes)
        with pytest.raises(ValueError):
            peer.capture.before_write(writes[-1])
        assert peer.port.writes == writes
        return journal

    return check


@pytest.mark.parametrize("rack_run", [inputs()[0]], indirect=True)
class TestInterrupted:
    @pytest.mark.parametrize("fault, stage, reason", [
        ("capability", "initial", "Missing D04 transport capabilities"),
        ("xy", "home", "Unexpected gantry endpoint"),
        ("waypoint", "home", "Unexpected gantry endpoint"),
        ("syringe", "home", "Regulators not homed"),
        ("pressure", "enable", "pressure outside positive envelope"),
        ("stale-width", "widths", "Wrong Water timing"),
    ])
    def test_startup(self, interrupt, rack_run, profile, tmp_path, fault, stage, reason):
        # History starts only after startup. An empty store makes this path
        # independent of D05 preparation, and a lookup here is a regression.
        store = CalibrationMemoryStore(root_dir=tmp_path / "CalibrationMemory")
        peer = WaterPeer(rack_run, profile, d04_geometry.review(*inputs()), tmp_path, history=(store, None))
        interrupt(peer, fault, reason, review=False)
        assert peer.stage == stage
        assert not any(e.kind == "lookup" for e in peer.trace.events)
        assert not any(frame[2] == mcu.CMD_MAP["OPEN_GRIPPER"] for frame in peer.port.writes)
        assert not rack_run.transfers and not rack_run.pending.exists() and not rack_run.credits

    @pytest.mark.parametrize("fault, reason", [
        ("prompt", "No operator confirmation"),
        ("pickup", "Interrupted app during pickup"),
        ("reserve", "Session closed"),
        ("boot", "Lost recorder"),
    ])
    def test_pickup(self, interrupt, peer, fault, reason):
        interrupt(peer, fault, reason, review=True)
        assert not peer.run.credits
        if fault == "prompt":
            commands = [frame[2] for frame in peer.port.writes]
            opened = mcu.CMD_MAP["OPEN_GRIPPER"]
            assert commands.count(opened) == 1 and commands[-1] == opened
            assert peer.run.pending.exists()
        if fault == "pickup":
            assert len(peer.run.transfers) == 1 and peer.run.pending.exists()

    def test_paused_close(self, interrupt, peer):
        journal = interrupt(peer, "paused-close", "Session closed", review=True)
        assert journal["close_requested"] and [c[0][0] for c in peer.run.credits] == ["A1", "B1"]
        assert not any(frame[2] == mcu.CMD_MAP["RESUME"] for frame in peer.port.writes)

    def test_unclear_after_return(self, interrupt, peer):
        interrupt(peer, "unclear", "Uncertain head or clearance", review=True)
        assert [c[0][0] for c in peer.run.credits] == ["A1", "B1", "C1", "D1"]

    @pytest.mark.parametrize("fault, reason", [
        ("vent", "Unsettled pressure"),
        ("bye", "BYE_DONE"),
        ("closing", "reset cause"),
        ("recorder", "Array status delivery differs"),
    ])
    def test_shutdown(self, interrupt, peer, fault, reason):
        interrupt(peer, fault, reason, review=False)
        assert [c[0][0] for c in peer.run.credits] == ["A1", "B1", "C1", "D1"]
        if fault == "bye":
            assert not peer.capture.closed
