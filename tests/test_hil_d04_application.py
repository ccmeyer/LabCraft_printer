"""Real Qt delivery and simulated post-stop inspection. No physical device factory."""

from contextlib import closing
import json
import sqlite3
from time import sleep
from types import SimpleNamespace
from uuid import uuid4

import pytest

import Machine_FreeRTOS as mcu
from tools import pi_hil_session as hil
from tools.qualification.hil import array_observer as obs, batch, d04_attended as service
from tools.qualification.hil import d04_geometry, d04_inspection as inspection, d04_link
from hil_water import WaterPeer
from hil_water_port import WaterSerial
from test_hil_d04 import _ack, _tlv
from test_hil_d04_qualification import (
    Bench, archive, clock, contact, image, inputs, machine, peer, profile, rack_run, run, water_history,
)


pytestmark = pytest.mark.parametrize("rack_run", [inputs()[0]], indirect=True)


def answer(prompt):
    return dict(challenge=batch.digest(prompt), operator=prompt["operator"],
                checks=dict.fromkeys(prompt["checks"], True))


def blocked(trial):
    grant = dict(trial.grant, session=str(uuid4()))
    with pytest.raises(hil.HilMachineBusy):
        with hil.PiHilSession.open(trial.folder, grant["session"], grant, boot="next-boot", clock=trial.clock,
                                   duration=batch.MAXIMUM, reserve=batch.RECOVERY, recovery_only=True,
                                   recovery_binding={"release": grant["release"]}):
            pytest.fail("A second owner inherited the inspection")


@pytest.mark.parametrize("fault", ["loaded", "release"])
def test_inspected_release_only(peer, image, clock, qtbot, experiment_model_factory, fault):
    prompts = []

    def state():
        pending = peer.run.pending
        return (obs.snapshot(peer.run.experiment), pending.read_bytes() if pending.exists() else None,
                tuple(peer.port.writes))

    def confirm(prompt):
        peer.link.require_quiescent()
        prompts.append((prompt, state()))
        return answer(prompt)

    trial, bench, journal = run(peer, image, clock, qtbot, experiment_model_factory, fault, inspect_stop=confirm)
    report = journal["report"]
    assert journal["state"] == "closed", report
    assert report["status"] == "failed" and "Interrupted" in report["stop"] and "service" not in report
    assert not report["admitted"] and report["recovery"]["verified"] and trial.analysis is None
    assert bench.calls[-3:] == ["quiesce", "restore", "postflight"]
    assert [r["stage"] for r in journal["requests"]] == ["candidate", "restore"]
    (prompt, original), = prompts
    assert original == state() and bool(original[1]) == (fault == "release")
    assert len(peer.port.writes) == bench.cut and len(peer.run.credits) == (0 if fault == "loaded" else 4)
    assert all(w[2] not in (mcu.GOODBYE, mcu.CMD_MAP["GRIPPER_OFF"]) for w in peer.port.writes)
    assert prompt["session"] == trial.grant["session"] and prompt["release"] == batch.RELEASE
    assert set(prompt["checks"]) == {"stopped", "drives_inhibited", "head_back_in_slot_1", "gripper_empty",
                                     "clear_of_rack", "pressure_ambient", "reset_and_vent_safe"}
    with closing(sqlite3.connect(trial.folder / "sessions.sqlite")) as db:
        assert db.execute("SELECT state,receipt FROM inhibited_work_v1").fetchone() == ("interrupted", None)
        assert db.execute("SELECT close_requested FROM sessions").fetchone() == (1,)
        row, = db.execute("SELECT prompt,decision FROM hil_rack_inspection_v1")
        assert json.loads(row[0]) == prompt and json.loads(row[1]) == report["inspection"]
        assert db.execute("SELECT clearance FROM hil_rack_hold_v1").fetchone() == (batch.digest(report["inspection"]),)
    hil.hil_require_idle(trial.folder)


@pytest.mark.parametrize("fault", [
    *inspection.CONDITIONS, "absent", "nonboolean", "wrong-operator", "nonce", "cancel", "time", "contact",
    "changed-boot", "lost-bench", "grant", "close", "altered", "worker", "changed-prompt", "active", "reopened",
    "restore", "release-safe", "postflight",
])
def test_stop_refusals(peer, image, clock, fault):
    geometry = peer.capture.collector.geometry
    bench = Bench(image, geometry, fault)
    bench.peer = peer
    bench.contact_owner = contact
    prompts = []

    def fail(watch):
        raise ValueError("child stopped")

    def confirm(prompt):
        prompts.append(prompt)
        reply = answer(prompt)
        if fault in inspection.CONDITIONS:
            reply["checks"][fault] = False
        if fault == "absent":
            return None
        if fault == "nonboolean":
            reply["checks"]["gripper_empty"] = 1
        if fault == "wrong-operator":
            reply["operator"] = "someone else"
        if fault == "nonce":
            return answer(dict(prompt, nonce="old"))
        if fault == "cancel":
            raise KeyboardInterrupt()
        if fault == "contact":
            clock.now += 3
        if fault == "changed-boot":
            clock.boot = "other"
        if fault == "lost-bench":
            bench.contact = False
        if fault == "grant":
            trial.grant["observer"] = "new"
        if fault == "close":
            hil.hil_request_close(trial.folder, trial.grant["session"])
        if fault == "reopened":
            peer.port.is_open = True
        with closing(sqlite3.connect(trial.folder / "sessions.sqlite", timeout=.2)) as db, db:
            assert db.execute("SELECT state FROM inhibited_work_v1").fetchone() == ("interrupted",)
            if fault == "time":
                clock.now += batch.MAXIMUM - batch.RESTORE + 1
                db.execute("UPDATE inhibited_contact_v1 SET contact=?", (clock.now,))
            if fault == "altered":
                db.execute("UPDATE hil_rack_hold_v1 SET binding='other'")
            if fault == "worker":
                db.execute("UPDATE inhibited_work_v1 SET worker=worker+1")
            if fault == "changed-prompt":
                db.execute("UPDATE hil_rack_inspection_v1 SET prompt='{}'")
        return reply

    bench.app = fail
    if fault == "active":
        bench.quiesce = lambda reason: None
    trial = service.Attended(geometry, clock=lambda: clock.now, inspect_stop=confirm)
    journal = trial.run(bench)
    report = journal["report"]
    assert journal["state"] == "recovery-required" and report["stop"] == "ValueError: child stopped", report
    assert not report["recovery"]["verified"] and not peer.port.writes
    assert len(prompts) == int(fault != "active")
    attempted = fault in ("restore", "release-safe", "postflight")
    assert ("inspection" in report) == attempted == ("restore" in bench.calls)
    assert [r["stage"] for r in journal["requests"]] == (["candidate", "restore"] if attempted else ["candidate"])
    blocked(trial)


class ThreadPort(WaterSerial):
    """The standard manual-pump fixture treats no bytes as EOF. Model a timed read instead."""
    def read(self, size):
        if not self.in_waiting:
            sleep(.001)
            return b""
        return super().read(size)


@pytest.mark.parametrize("fault", ["premature", "capabilities", "lost-hold", "machine", "duplicate",
                                   "geometry", "unconfirmed"])
def test_application_reader(rack_run, profile, image, clock, tmp_path, qtbot, fault):
    port = ThreadPort()
    opened = []

    def factory(name, baud, **options):
        opened.append((name, baud, options))
        return port.open_fake(name, baud, **options)

    c = rack_run.controller
    c.machine = board = d04_link.ApplicationMachine(c.model, black_box_log_dir=tmp_path, serial_factory=factory)
    geometry = d04_geometry.review(*inputs())
    c.machine_data_paths.machine_uuid = geometry.machine_uuid
    link = d04_link.ApplicationLink(c, profile, geometry, obs.Observer(), SimpleNamespace(pending=None), lambda: None)
    bench = Bench(image, geometry)
    bench.peer = SimpleNamespace(link=link, capture=link.capture, run=rack_run)
    bench.contact_owner = contact
    trial = service.Attended(geometry, clock=lambda: clock.now)

    def app(watch):
        hello = link.capture.hello
        caps = mcu.REQUIRED_TRANSPORT_CAPS | mcu.TRANSPORT_CAP_REGULATOR_MOTION | mcu.TRANSPORT_CAP_DISPENSE_RESULT
        if fault == "capabilities":
            caps &= ~mcu.TRANSPORT_CAP_DISPENSE_RESULT
        port.append_inbound(_ack(mcu.HELLO_ACK, hello, _tlv(mcu.ACK_TLV_CAPABILITIES, caps.to_bytes(4, "little"))))
        qtbot.waitUntil(lambda: board._transport_ready or bool(link.capture.collector.failure), timeout=1500)
        if fault == "lost-hold":
            with closing(sqlite3.connect(trial.folder / "sessions.sqlite")) as db, db:
                db.execute("UPDATE hil_rack_hold_v1 SET binding='other'")
        board._write_frame(mcu.build_frame(mcu.GOODBYE, hello+1))
        pytest.fail("Unapproved disconnect reached port")

    if fault == "machine":
        c.machine_data_paths.machine_uuid = "other"
    if fault == "unconfirmed":
        rack_run.rack.slots[0].confirmed = False
    if fault == "duplicate":
        rack_run.rack.slots[1].printer_head = rack_run.head
    if fault == "geometry":
        rack_run.rack.calibrations["rack_position_Right"]["Y"] += 1
    bench.app = app
    journal = trial.run(bench)
    qtbot.wait(10)
    assert journal["state"] == "recovery-required" and "restore" not in bench.calls
    assert journal["report"]["clearance"] == "unconfirmed"
    if fault in ("machine", "unconfirmed", "duplicate", "geometry"):
        assert not opened and not port.writes and not link.reader.isRunning()
        blocked(trial)
        return
    assert opened == [(d04_link.PORT, 115200, dict(exclusive=True, timeout=0.1, write_timeout=.25))], journal["report"]
    assert len(port.writes) == 1 and port.writes[0][2] == mcu.HELLO, journal["report"]
    expected = {"capabilities": "Missing D04 transport", "premature": "Unexpected D04 lifecycle",
                "lost-hold": "Lost D04 rack hold"}
    assert expected[fault] in str(link.capture.collector.failure), journal["report"]
    assert [e.kind for e in link.trace.events][:3] == ["hello", "read", "delivery"]
    link.require_quiescent()
    with pytest.raises(ValueError):
        board.connect_water(link, board._worker)
    with pytest.raises(ValueError):
        board.reset_mcu_board()
    assert len(opened) == 1 and not port.is_open
    blocked(trial)


class ThreadPeer(WaterPeer):
    """Feed only bytes. The application's QThread decodes and delivers them."""

    def feed(self, data):
        target = self.reader.receive_snapshot()["frame_count"] + (2 if data[2] == mcu.CMD_STATUS else 1)
        self.port.append_inbound(data)

        def delivered():
            return (self.reader.receive_snapshot()["processed_count"] >= target or self.capture.closed
                    or bool(self.capture.collector.failure))

        self.qtbot.waitUntil(delivered, timeout=1500)
        if self.capture.collector.failure:
            raise ValueError(self.capture.collector.failure)
        if not self.capture.closed:
            self.board.pump_send_queue()


class TestThreadedJourney:
    @pytest.fixture
    def machine(self, qapp, tmp_path):
        self.port = ThreadPort()
        board = d04_link.ApplicationMachine(SimpleNamespace(), black_box_log_dir=tmp_path,
                                            serial_factory=self.port.open_fake)
        # RackRun builds a calibrated experiment on a preconnected machine.
        # WaterPeer invalidates it before the session starts.
        board._transport_ready = True
        board._transport_capabilities = mcu.REQUIRED_TRANSPORT_CAPS | mcu.TRANSPORT_CAP_REGULATOR_MOTION
        board._regulator_session = 123
        board.command_queue.command_number = 40
        board.ser = self.port
        yield board
        board._regulator_timer.stop()
        board.stop_execution_timer()
        board._stop_mcu_response_watchdog()

    @pytest.mark.parametrize("fault", [None, "pickup"])
    def test_full_app(self, rack_run, profile, image, clock, qtbot, tmp_path, experiment_model_factory, fault):
        geometry = d04_geometry.review(*inputs())
        rack_run.controller.machine_data_paths.machine_uuid = geometry.machine_uuid
        child = ThreadPeer(rack_run, profile, geometry, tmp_path, threaded_port=self.port)
        child.qtbot = qtbot
        child.fault = fault
        bench = Bench(image, geometry)
        bench.peer = child
        bench.contact_owner = contact
        bench.app = lambda watch: child.exercise(qtbot, experiment_model_factory)

        def confirm(prompt):
            child.link.require_quiescent()
            assert rack_run.pending.exists()
            return answer(prompt)

        trial = service.Attended(geometry, clock=lambda: clock.now, inspect_stop=confirm)
        journal = trial.run(bench)
        report = journal["report"]
        if fault:
            assert "Interrupted app during pickup" in report["stop"] and report["status"] == "failed"
            assert journal["state"] == "closed" and report["recovery"]["verified"]
            assert "inspection" in report and "service" not in report
            assert rack_run.pending.exists() and not rack_run.credits
            assert all(w[2] not in (mcu.GOODBYE, mcu.CMD_MAP["GRIPPER_OFF"]) for w in self.port.writes)
            child.link.require_quiescent()
            hil.hil_require_idle(trial.folder)
            return
        assert report["status"] == "passed", (report["stop"], child.capture.collector.failure, report["recovery"])
        assert journal["state"] == "closed" and report["recovery"]["verified"]
        assert [c[0][0] for c in rack_run.credits] == ["A1", "B1", "C1", "D1"]
        assert not self.port.is_open and not child.reader.isRunning()
        assert child.reader.receive_snapshot()["processed_count"] > 100
        assert trial.analysis["coverage"]["boot"] == 75 and not report["admitted"]
        archive(trial, journal, tmp_path)
        hil.hil_require_idle(trial.folder)
