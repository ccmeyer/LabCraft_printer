"""One status-driven Water run through the guarded app, independent serial peer and journal."""
from contextlib import closing
from dataclasses import replace
import sqlite3
from time import monotonic, sleep
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QObject

import Machine_FreeRTOS as mcu
from test_hil_d04 import bounds, journey, machine, profile, rack_run, _ack, _frame, _outcome, _tlv
from test_hil_d04_development import configured, prepare, image, clock, Bench, archive, contact, answer
from tools.qualification.hil import d05_history
from tools.qualification.hil import array_observer as obs, d04_attended, d04_development, d04_simulation
from tools.qualification.hil.d04_feedback import WaterRun
from hil_water_port import WaterPort


def feedback_peer(app, tmp_path):
    store, stream = d05_history.prepare(tmp_path)
    trace = obs.Observer()
    probe = obs.HistoryProbe(QObject(), store, stream, trace)
    return WaterRun(app, trace, probe)


def test_d04_status_during_progress_save(journey):
    """Split the A1 terminal burst into two reads around the durable save."""
    from tools.qualification.hil import array_replay, d04_replay

    route, events, reopened = journey
    i = next(i for i, event in enumerate(events) if event.kind == "saving")
    first, depth, second, position, saving, credit, saved = events[i-4:i+3]
    assert [e.kind for e in events[i-4:i+3]] == [
        "read", "delivery", "read", "delivery", "saving", "credit", "saved"]
    burst = first.value[0] + second.value[0]
    end = burst[1] + 4
    start = events[:i-4] + [replace(first, value=(burst[:end], 0)), depth]
    at = (credit.at + saved.at) // 2
    read = obs.Event(at, "read", (burst[end:], 0))
    delivered = replace(position, at=saved.at, value=(*position.value[:2], at))
    finish = [saved, delivered] + events[i+3:]
    trace = start + [saving, credit, read] + finish
    with pytest.raises(ValueError, match="unread evidence at saved"):
        first_delivery = replace(depth, value=(route.recipe.generation, 1, depth.value[2]))
        list(array_replay._traffic([start[-2], first_delivery, saving, credit, read, saved], route.recipe))
    report = d04_replay.assess(route, trace, reopened)
    assert [w["receipt_count"] for w in report["printing"]["wells"]] == [1, 2, 2, 2]
    assert not report["admitted"] and not report["physical_qualification"]

    def reject(changed, reason):
        with pytest.raises(ValueError, match=reason):
            list(array_replay._traffic(start + changed, route.recipe, report_split=True))

    reject([replace(read, at=saving.at), saving, credit] + finish, "unread evidence at saving")
    reject([saving, replace(read, at=credit.at), credit] + finish, "unread evidence at credit")
    reject([saving, credit, read, saved], "Undelivered array evidence")
    reject([saving, credit, read, saved] + events[i+3:], "Wrong reader snapshot")
    late = at + 2_500_000_000
    reject([saving, credit, read, saved, replace(delivered, at=late, value=(*position.value[:2], late))],
           "Serial silence")
    raw = read.value[0]
    fields = mcu.parse_tlvs(raw[3:-2])
    fields.pop(mcu.TAG_DISPENSE_RESULT)
    body = raw[2:3] + b"".join(_tlv(tag, value) for tag, value in fields.items())
    seq = mcu.parse_tlv_payload(raw[3:-2])["Current_command"]
    other = _outcome(session=route.recipe.session, seq=seq, requested=9, counts=(9,) * 4)
    changed = _frame(body + _tlv(mcu.TAG_DISPENSE_RESULT, other))
    for value in ((raw[:-1], 0), (raw + raw[:1], 0), (raw, 1), (_ack(mcu.CMD_QUEUE_ACK, seq), 0),
                  (_frame(body), 0), (changed, 0)):
        reject([saving, credit, replace(read, value=value)] + finish, "unread evidence at saved")


def assert_resumed_at_b1(child, fault):
    """Inspect the actual deliveries before the first move toward C1."""
    from tools.qualification.hil import array_replay

    route = child.collector.route
    traffic = array_replay._traffic(child.trace.events, route.recipe, report_split=True)
    resume = next(at for at, kind, val in traffic
                  if kind == "write" and val[0][2] == mcu.CMD_MAP["RESUME"])
    feedback = []
    for at, kind, val in traffic:
        if kind in ("write", "split_write"):
            assert val[0][2] == mcu.CMD_MAP[route.commands[child.collector.guard.pause_at][0]]
            break
        if kind == "frame" and val[0][0] == mcu.CMD_STATUS:
            row = mcu.parse_tlv_payload(val[0][1:])
            if val[1] > resume and not row["Transport_paused"]:
                feedback.append(row)
    else:
        pytest.fail("No movement toward C1")
    if fault in ("race", "early"):
        assert feedback and "cmd_depth" in feedback[0]  # The message that used to release C1.
    seq = route.frontier + child.collector.guard.pause_at
    terminal = [row for row in feedback if row["Current_command"] == row["Last_accepted"]
                == row["Last_completed"] == row["Last_retired"] == seq]
    assert any(row.get("cmd_depth") == 0 for row in terminal)
    assert any(row.get("print_active") == row.get("refuel_active") == 1
               and tuple(row[k] for k in "XYZ") == route.plate.mapped[1][1] for row in terminal)


@pytest.mark.parametrize("fault", [None, "race", "early", "partial", "open", "loaded", "position", "session",
                                   "pressure", "lost", "withdrawn", "bye", "moved-port", "expired-open",
                                   "wrong-device", "fixture-replaced"])
def test_feedback(configured, image, clock, qtbot, tmp_path, fault, monkeypatch):
    port = WaterPort(fault)
    folder = tmp_path / "app"
    folder.mkdir()
    opened = []

    def factory(*args, **kwargs):
        db = child.board._worker.permit.db
        opened.append((db.in_transaction, list(prompts)))
        port.open_fake(*args, **kwargs)
        if fault == "expired-open":
            clock.now += 3
        if fault == "fixture-replaced":
            db.execute("UPDATE d04_confirmation_v1 SET decision=NULL")
        if fault == "wrong-device":
            port.name = port.port = "/dev/ttyUSB0"
        return port

    with d04_development.bootstrap(configured, folder, serial_factory=factory) as app:
        prepare(app)
        child = feedback_peer(app, tmp_path)
        queued = []
        if fault is None:
            # The reader continues while the UI persists and validates a decision.
            # Force an actual queued callback at both boundaries without pumping Qt.
            from tools.qualification.hil.d04_confirmations import Confirmations
            original = Confirmations.confirm

            def delayed(worker, stage):
                original(worker, stage)
                if stage in ("open", "withdrawn"):
                    until = monotonic() + 1
                    while monotonic() < until:
                        rx = child.link.reader.receive_snapshot()
                        if rx["frame_count"] > rx["processed_count"]:
                            queued.append(stage)
                            return
                        sleep(.002)
                    pytest.fail("No status arrived during the operator decision")

            monkeypatch.setattr(Confirmations, "confirm", delayed)
        pending = app.context.paths.metadata_root / "rack-transfer.pending"
        bench = Bench(image, app.geometry)
        bench.peer = SimpleNamespace(capture=child.capture, sent=port.sent, link=child.link,
                                     run=SimpleNamespace(pending=pending))
        bench.contact_owner = contact
        prompts = []

        def ask(prompt, service):
            stage = prompt["stage"]
            prompts.append(stage)
            until = monotonic() + .08
            while monotonic() < until:
                service()
                qtbot.wait(3)
            if fault == "moved-port" and stage == "loaded":
                port.exclusive = False
                assert len(port.writes) == 17
            if fault == "lost" and stage == "loaded":
                bench.contact = False
            if stage != fault:
                return answer(prompt)

        class Trial(d04_attended.Attended):
            def collect(self, owner, bench, result, watch, token):
                with closing(sqlite3.connect(self.folder / "sessions.sqlite")) as db:
                    worker = d04_attended.Worker(db, self.grant, result, token, child.capture, watch)
                    bench.app = lambda watch: child.run(worker, self.grant, result, ask)
                    d04_simulation.Rehearsal.service(self, owner, bench, result, worker.check)
                    worker.retired()

        trial = Trial(app.geometry, clock=lambda: clock.now, development=app, ask=ask)
        journal = trial.run(bench)
        report = journal["report"]
        assert opened == [(True, ["fixture"])]
        codes = [f[2] for f in port.writes]
        details = (report["stop"], child.collector.failure, prompts, len(codes), port.sent, codes[-6:])
        assert not port.is_open and not child.link.reader.isRunning(), details
        if fault in (None, "race", "early"):
            assert report["status"] == "passed", details
            if fault is None:
                assert queued == ["open", "withdrawn"]
            assert trial.analysis["printing"]["between_wells"] == (fault in ("race", "early"))
            assert prompts == ["fixture", "open", "loaded", "withdrawn"]
            assert port.dispenses == 4 and port.drops == 40 and not pending.exists()
            assert codes.count(mcu.CMD_MAP["PAUSE"]) == codes.count(mcu.CMD_MAP["RESUME"]) == 1
            assert codes[-1] == mcu.GOODBYE and report["recovery"]["verified"]
            assert_resumed_at_b1(child, fault)
            archive(trial, journal, tmp_path)
            return
        assert report["status"] == "failed" and journal["state"] == "recovery-required", details
        assert "restore" not in bench.calls and "service" not in report, details
        if fault in ("wrong-device", "expired-open", "fixture-replaced"):
            assert not codes and not port.is_open and not child.link.reader.isRunning(), details
            assert not pending.exists() and prompts == ["fixture"]
        if fault == "moved-port":
            assert len(codes) == 17 and "Unexpected D04 serial connection" in str(child.collector.failure), details
        if fault == "bye":
            assert codes[-1] == mcu.GOODBYE and port.drops == 40, details
        else:
            assert not {mcu.GOODBYE, mcu.CMD_MAP["GRIPPER_OFF"]}.intersection(codes), details
            assert mcu.CMD_MAP["RESUME"] not in codes or fault == "withdrawn", details
            expected = {"withdrawn": 4, "pressure": 2, "position": 2, "session": 2}
            assert port.dispenses == expected.get(fault, 0), details
            assert pending.exists() == (fault in ("open", "partial")), details


def _pending_guard():
    from tools.qualification.hil.d04 import Guard

    route = SimpleNamespace(frontier=20, commands=(("DISPENSE",), ("DISPENSE",)),
                            endpoints=lambda: ((0, 0, 0), (10, 20, 30), (100, 200, 300)),
                            plate=SimpleNamespace(mapped=(None, ("B1", (100, 200, 300)))))
    guard = Guard(route, route.frontier)
    guard.index, guard.control, guard.pending_b1 = 2, 1, b"original"
    return guard


@pytest.mark.parametrize("fault", ["valid", "missing-depth", "missing-xyz", "stale", "future",
                                   "changed", "active", "backlog", "retired", "unpaused", "receipt"])
def test_resume_unfinished_b1(fault):
    guard = _pending_guard()
    row = dict(Current_command=22, Last_completed=21, Last_retired=21, Last_accepted=22,
               Transport_paused=1)
    if fault != "missing-depth":
        guard.observe(dict(row, cmd_depth=int(fault == "backlog")), 1)
    if fault == "receipt":
        row["Dispense_result"] = {"seq": 22}
    if fault == "retired":
        row.update(Last_completed=22, Last_retired=22)
    if fault == "unpaused":
        row["Transport_paused"] = 0
    if fault != "missing-xyz":
        active = int(fault in ("active", "unpaused"))
        guard.observe(dict(row, X=100, Y=200, Z=300, print_active=active, refuel_active=active), 2)
    if fault == "valid":
        guard.resume(3, b"original", 1)
        return
    now = {"stale": 2_500_000_001, "future": 1}.get(fault, 3)
    with pytest.raises(ValueError, match="Unverified pending"):
        guard.resume(now, b"other" if fault == "changed" else b"original", 1)


def test_missing_regulator_feedback_blocks_next_move():
    guard = _pending_guard()
    guard.open = True
    row = dict(Current_command=22, Last_completed=22, Last_retired=22, Last_accepted=22,
               Transport_paused=1, X=100, Y=200, Z=300, print_active=0, refuel_active=0)
    guard.observe(row, 1)
    guard.control = 2
    guard.observe(dict(row, Transport_paused=0, cmd_depth=0), 2)
    with pytest.raises(ValueError, match="before regulator restart"):
        guard.check(b"")
    with pytest.raises(ValueError, match="Wrong B1 restart position"):
        guard.observe(dict(row, Transport_paused=0, X=101, print_active=1, refuel_active=1), 3)
    guard.observe(dict(row, Transport_paused=0, print_active=1, refuel_active=1), 4)
    assert not guard.regulation_held
