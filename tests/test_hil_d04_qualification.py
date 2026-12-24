"""Offline only. Use two connections to a temporary Pi journal and a fake board."""

from contextlib import closing
from dataclasses import replace
import json
import os
from pathlib import Path
import sqlite3
import sys
from types import SimpleNamespace
from uuid import uuid4

import pytest

import Machine_FreeRTOS as mcu

from tools import hil_pilot_contract as contract, pi_hil_session as hil
from tools.qualification.hil import app_qualification, batch, d04_attended as service
from tools.qualification.hil import d04_qualification as water, inhibited
from test_hil_d04_session import Bench, encode, image, inputs, machine, peer, profile, rack_run, water_history


@pytest.fixture
def clock(monkeypatch):
    # Model a parent and child in this process without changing the OS or Pi modules.
    state = SimpleNamespace(now=1., boot="mock-host", parent=os.getpid())
    monkeypatch.setattr(inhibited, "os", SimpleNamespace(getppid=lambda: state.parent, getpid=os.getpid))
    monkeypatch.setattr(inhibited, "hil", SimpleNamespace(hil_boot_id=lambda: state.boot,
                                                         hil_clock=lambda: state.now))
    return state


def contact(owner, observer):
    with owner.conn:
        owner.conn.execute("CREATE TABLE inhibited_contact_v1(session TEXT PRIMARY KEY, contact REAL)")
        owner.conn.execute("INSERT INTO inhibited_contact_v1 VALUES (?,?)", (owner.id, owner.clock()))


def run(peer, image, clock, qtbot, factory, fault=None, *, inspect_stop=None):
    geometry = peer.capture.collector.geometry
    bench = Bench(image, geometry, fault)
    bench.peer = peer
    bench.contact_owner = contact
    peer.fault = fault
    trial = service.Attended(geometry, clock=lambda: clock.now, inspect_stop=inspect_stop)

    def app(watch):
        worker = peer.transmit.__self__
        bench.worker = worker
        permit = worker.permit
        with pytest.raises(ValueError, match="Unapproved app"):
            app_qualification.check_binding(permit.binding, permit.session)
        if fault == "changed-boot":
            clock.boot = "reboot"
        if fault == "stale":
            clock.now += 3
        if fault == "parent":
            clock.parent += 1
        if fault == "altered":
            with permit.db:
                permit.db.execute("UPDATE inhibited_work_v1 SET binding='{}'")
        if fault == "deadline":
            clock.now += 900
            with permit.db:
                permit.db.execute("UPDATE inhibited_contact_v1 SET contact=?", (clock.now,))
        if fault == "reserve":
            clock.now += batch.MAXIMUM - batch.RECOVERY
        if fault == "closed":
            hil.hil_request_close(trial.folder, trial.grant["session"])
        if fault in ("stale", "parent", "changed-boot", "altered", "deadline", "reserve", "closed"):
            worker.check()
            pytest.fail("Worker survived refusal")
        if fault == "partial":
            def partial(frame, send):
                return worker.transmit(frame, (lambda data: len(data)-1) if peer.capture.uncertain else send)
            peer.transmit = partial
        if fault == "lost":
            check = peer.capture.before_write

            def drop(frame):
                check(frame)
                if peer.capture.uncertain:
                    with permit.db:
                        permit.db.execute("UPDATE inhibited_contact_v1 SET contact=NULL")
            peer.capture.before_write = drop
        if fault in ("loaded", "parked", "returned"):
            handoff = peer.handoff

            def interrupt(name):
                handoff(name)
                if name == fault:
                    bench.cut = len(peer.port.writes)
                    raise KeyboardInterrupt(f"Interrupted at {name}")

            peer.handoff = interrupt
        if fault == "release":
            status = peer.status

            def stop_at_open(**fields):
                status(**fields)
                if len(peer.run.transfers) == 2:
                    bench.cut = len(peer.port.writes)
                    raise ValueError("Interrupted before withdrawal")

            peer.status = stop_at_open
        if fault in ("duplicate", "position"):
            def clearance():
                bench.cut = len(peer.port.writes)
                if fault == "duplicate":
                    peer.run.rack.slots[1].printer_head = peer.run.head
                else:
                    peer.ctrl.expected_position["X"] += 1
                return True

            peer.clearance = clearance
        if fault in ("off", "goodbye", "hold"):
            check = peer.capture.before_write
            target = mcu.GOODBYE if fault == "goodbye" else mcu.CMD_MAP["GRIPPER_OFF"]

            def change_before_write(frame):
                check(frame)
                if frame[2] == target:
                    bench.cut = len(peer.port.writes)
                    if fault == "hold":
                        with permit.db:
                            permit.db.execute("UPDATE hil_rack_hold_v1 SET binding='changed'")
                    else:
                        peer.run.rack.slots[0].printer_head = None

            peer.capture.before_write = change_before_write
        try:
            return peer.exercise(qtbot, factory)
        except Exception as exc:
            if peer.capture.collector.failure:
                raise ValueError(peer.capture.collector.failure) from exc
            raise

    if fault in ("lost", "partial", "pickup", "unclear", "prompt", "loaded", "parked", "release", "returned",
                 "duplicate", "position", "off", "goodbye", "hold"):
        bench.safe_to_reset = lambda: True  # Transient fixture state cannot overrule the journal.
    bench.app = app
    return trial, bench, trial.run(bench)


def archive(trial, journal, tmp_path):
    route, events, reopened, pressure = trial.recording
    (tmp_path / "attended.json").write_text(json.dumps(dict(
        journal=journal, grant=trial.grant, route=route, events=events, reopened=reopened,
        pressure=pressure, report=trial.analysis), default=encode), encoding="utf8")
    with closing(sqlite3.connect(trial.folder / "sessions.sqlite")) as db:
        service.verify_work(db, json.loads(json.dumps(trial.grant)), journal["report"], trial.recording)
        with closing(sqlite3.connect(tmp_path / "attended.sqlite")) as copy:
            db.backup(copy)


@pytest.mark.parametrize("rack_run", [inputs()[0]], indirect=True)
def test_attended(peer, image, clock, qtbot, experiment_model_factory, tmp_path):
    trial, bench, journal = run(peer, image, clock, qtbot, experiment_model_factory)
    report = journal["report"]
    assert journal["state"] == "closed" and report["status"] == "passed", report["stop"]
    assert bench.worker.writes == len(peer.port.writes) and bench.worker.writes > 40
    assert [c[0][0] for c in peer.run.credits] == list(water.d04.WELLS)
    assert trial.analysis["coverage"]["boot"] == 75
    assert [s["stage"] for s in journal["requests"]] == ["candidate", "restore"]
    archive(trial, journal, tmp_path)
    with closing(sqlite3.connect(trial.folder / "sessions.sqlite")) as db:
        with pytest.raises(ValueError):
            service.verify_work(db, trial.grant, dict(report, service=""), trial.recording)
        with pytest.raises(ValueError):
            service.verify_work(db, trial.grant, report, (*trial.recording[:3], {}))
        with pytest.raises(ValueError):
            service.verify_work(db, dict(trial.grant, observer="changed"), report, trial.recording)
        with closing(sqlite3.connect(":memory:")) as damaged:
            db.backup(damaged)
            with damaged:
                damaged.execute("UPDATE hil_rack_hold_v1 SET clearance=NULL")
                with pytest.raises(ValueError, match="rack hold"):
                    service.verify_work(damaged, trial.grant, report, trial.recording)
            damaged.execute("UPDATE inhibited_work_v1 SET state='claimed'")
            with pytest.raises(ValueError, match="service incomplete"):
                service.verify_work(damaged, trial.grant, report, trial.recording)
        service.verify_work(db, trial.grant, report, trial.recording)
    hil.hil_require_idle(trial.folder)


@pytest.mark.parametrize("rack_run", [inputs()[0]], indirect=True)
@pytest.mark.parametrize("fault", ["lost", "partial", "prompt", "pickup", "unclear", "bye", "recorder",
                                   "parent", "changed-boot", "stale", "altered", "deadline", "reserve", "closed"])
def test_unsealed_service_requires_inspection(peer, image, clock, qtbot, experiment_model_factory, fault):
    trial, bench, journal = run(peer, image, clock, qtbot, experiment_model_factory, fault)
    assert journal["state"] == "recovery-required" and journal["report"]["status"] == "failed"
    assert "restore" not in bench.calls and "service" not in journal["report"]
    with pytest.raises(hil.HilMachineBusy, match="Rack clearance"):
        hil.hil_require_idle(trial.folder)
    refuse_reentry(trial)
    if fault in ("lost", "partial"):
        assert len(peer.port.writes) == 11 and not peer.run.credits
        assert ("Lost contact" if fault == "lost" else "Incomplete D04") in peer.capture.collector.failure
        assert peer.capture.collector.failure in journal["report"]["stop"]
    if fault in ("parent", "changed-boot", "stale", "altered", "deadline", "reserve", "closed"):
        assert not peer.port.writes


def refuse_reentry(trial):
    grant = dict(trial.grant, session=str(uuid4()))
    with pytest.raises(hil.HilMachineBusy, match="Rack clearance"):
        with hil.PiHilSession.open(trial.folder, grant["session"], grant, boot="next-boot", clock=trial.clock,
                                   duration=batch.MAXIMUM, reserve=batch.RECOVERY, recovery_only=True,
                                   recovery_binding={"release": grant["release"]}):
            pytest.fail("An unresolved worker admitted another owner")
    assert hil.hil_lookup(trial.folder, grant["session"])["state"] == "unknown"


@pytest.mark.parametrize("rack_run", [inputs()[0]], indirect=True)
@pytest.mark.parametrize("fault", ["loaded", "parked", "release", "returned", "duplicate", "position",
                                   "off", "goodbye", "hold"])
def test_no_automatic_recovery_with_water_head(peer, image, clock, qtbot, experiment_model_factory, fault):
    trial, bench, journal = run(peer, image, clock, qtbot, experiment_model_factory, fault)
    assert journal["state"] == "recovery-required" and journal["report"]["clearance"] == "unconfirmed"
    assert [r["stage"] for r in journal["requests"]] == ["candidate"] and "restore" not in bench.calls
    assert peer.capture.collector.failure and not peer.port.is_open
    assert len(peer.port.writes) == bench.cut and len(peer.run.credits) == (0 if fault == "loaded" else 4)
    codes = [frame[2] for frame in peer.port.writes]
    assert mcu.GOODBYE not in codes
    assert codes.count(mcu.CMD_MAP["GRIPPER_OFF"]) == int(fault == "goodbye")
    if fault in ("loaded", "parked", "returned"):
        assert not peer.run.pending.exists()  # A completed transfer alone cannot release the session.
        peer.run.inventory(fault != "returned")
    if fault == "release":
        assert peer.run.pending.exists() and peer.run.transfers[-1][2] is None
    if fault in ("off", "goodbye", "duplicate"):
        assert "rack return" in peer.capture.collector.failure
    if fault == "hold":
        assert "Lost D04 rack hold" in peer.capture.collector.failure
    refuse_reentry(trial)


def test_no_live_route(monkeypatch, tmp_path, capsys):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "tools"))
    import run_timed_safe_pilot as runner

    head = runner.firmware._git_text(runner.firmware.REPO_ROOT, "rev-parse", "HEAD")
    argv = ["--pi-host", "offline.invalid", "--run-id", str(uuid4()), "--output-root", str(tmp_path),
            "--d04-candidate", head]
    with pytest.raises(ValueError, match="preview-only"):
        runner.execute(SimpleNamespace(d04_candidate=head), tmp_path, started=0, started_utc="")
    monkeypatch.setattr(runner, "execute", lambda *a, **kw: pytest.fail("unexpected dispatch"))
    assert runner.main(argv + ["--execute", "--operator", "mock", "--expires-utc", "2099-01-01T10:00:00Z",
                               "--attended-confirmation", contract.C01_CONFIRMATION]) == 1
    assert "preview-only" in capsys.readouterr().err
    with pytest.raises(SystemExit):
        runner.main(argv + ["--dry-run", "--d03-candidate", head])
    assert runner.main(argv[:-1] + ["other", "--dry-run"]) == 1
    assert "exact HEAD" in capsys.readouterr().err
    git_text = runner.firmware._git_text
    monkeypatch.setattr(runner.firmware, "_git_text", lambda repo, *args:
                        "" if args[0] == "status" else git_text(repo, *args))
    assert runner.main(argv + ["--dry-run"]) == 0
    plan = json.loads(capsys.readouterr().out)
    assert plan["admitted"] is False and plan["profile"] == "d04" and plan["parent"] is None
    assert not list(tmp_path.iterdir())
    assert "d04" not in contract.APP_CASES
    for params in [dict(d04={}), dict(action="attended-d04"), dict(c01={}, d04={})]:
        with pytest.raises(ValueError, match="preview-only"):
            contract.check_inhibited_request(params)
    with pytest.raises(ValueError):
        contract.qualification_plan(plan["candidate"], app_scope="d04")
    with pytest.raises(ValueError):
        app_qualification.trial_for(dict(plan, admitted=True))


def test_fixed_preview():
    image, stamp = contract.EXIT_REVIEW_BUILD
    candidate = dict(commit="f"*40, sha256=image, build_stamp=stamp)
    plan = water.preview(candidate)
    assert plan["reviewed_image"] and not plan["admitted"] and plan["prior"] == water.PRIOR
    assert plan["helper_sha256"] == contract.D04_HELPER_SHA256
    assert plan["observer_s"] == contract.D04_OBSERVER_S
    assert contract.requires_windows_heartbeat(dict(action="attended-d04"))
    assert plan["app_source"] == water.APP_SOURCE and plan["parent"] is None
    assert plan["downloads"] == 2 and plan["reset"]["count"] == 0 and plan["pairs"] == 40
    item, = plan["items"]
    assert item["seconds"] + plan["install_s"] + plan["reserve_s"] <= plan["maximum_s"]
    assert item["recipe_sha256"] == batch.digest(item["recipe"])
    assert item["recipe"]["wells"] == ["A1", "B1", "C1", "D1"]
    assert item["recipe"]["pause_during"] == "B1" and item["recipe"]["resources"] == "D05"
    assert not water.preview(dict(candidate, build_stamp="other"))["reviewed_image"]
    assert not water.preview(dict(candidate, sha256="e"*64))["reviewed_image"]


@pytest.mark.parametrize("changed", [None, "parent", "merge-base", "v5-base", "delta", "app", "firmware", "tag"])
def test_stage(changed):
    def git(repo, cmd, *args):
        if cmd == "rev-list":
            return "head base" + (" other" if changed == "parent" else "")
        if cmd == "merge-base":
            if args == (water.APP_SOURCE, "base"):
                return "old" if changed == "merge-base" else water.APP_SOURCE
            assert args == (contract.EXIT_REVIEW_SOURCE, water.APP_SOURCE)
            return "old" if changed == "v5-base" else contract.EXIT_REVIEW_SOURCE
        if cmd == "tag":
            return "v0" if changed == "tag" else ""
        assert cmd == "diff"
        if "--no-renames" in args:
            return "tools" if changed == "delta" else "firmware/artifacts/LabCraft_firmware.bin"
        if "FreeRTOS-interface" in args:
            assert args == ("--name-only", water.APP_SOURCE, "head", "--", "FreeRTOS-interface")
            return "changed" if changed == "app" else ""
        assert args == ("--name-only", contract.EXIT_REVIEW_SOURCE, "head", "--",
                        "firmware", ":(exclude)firmware/artifacts/LabCraft_firmware.bin")
        return "changed" if changed == "firmware" else ""

    if changed:
        with pytest.raises(ValueError, match="Different D04"):
            water.check_stage(None, "head", git)
    else:
        water.check_stage(None, "head", git)


@pytest.mark.parametrize("rack_run", [inputs()[0]], indirect=True)
@pytest.mark.parametrize("fault", ["geometry", "install", "observer", "contact", "second", "spent", "wrong-child"])
def test_refuse_foreign_or_spent_work(peer, image, clock, fault, monkeypatch):
    geometry = peer.capture.collector.geometry
    bench = Bench(image, geometry)
    trial = service.Attended(geometry, clock=lambda: clock.now)
    grant = trial.grant
    with hil.PiHilSession.open(trial.folder, grant["session"], grant, boot=clock.boot,
                               clock=trial.clock, duration=batch.MAXIMUM, reserve=batch.RECOVERY,
                               recovery_binding={"release": grant["release"]}) as owner:
        result = owner.execute("candidate-1", "candidate", grant["candidates"][0], bench.install,
                               timeout_s=batch.INSTALL)
        result = dict(result, source=grant["source"], binding=batch.digest(grant), session=owner.id, admitted=False)
        contact(owner, grant["observer"])
        inhibited.initialize_work(owner)
        if fault == "install":
            result["boot"] += 1
        if fault == "observer":
            grant["observer"] = "different"
        if fault == "contact":
            clock.now += 4
        if fault in ("install", "observer", "contact"):
            with pytest.raises(ValueError):
                service._reserve(owner, grant, result)
            assert not owner.conn.execute("SELECT * FROM inhibited_work_v1").fetchall()
            return
        _, token = service._reserve(owner, grant, result)
        if fault == "second":
            with pytest.raises(ValueError, match="spent"):
                service._reserve(owner, grant, result)
            with pytest.raises(hil.HilMachineBusy, match="Rack clearance"):
                owner.execute("close", "restore", grant["release"], bench.restore, timeout_s=batch.RESTORE)
            with pytest.raises(hil.HilMachineBusy, match="Rack clearance"):
                owner.dfu_permit("close", "unused", grant["release"][1], strict=True)
            with pytest.raises(hil.HilMachineBusy, match="Rack clearance"):
                owner.finish({}, verified=True)
            assert "restore" not in bench.calls and not owner.conn.execute("SELECT * FROM dfu_permits").fetchall()
            monkeypatch.setattr(hil, "hil_is_printer_host", lambda: True)
            monkeypatch.setattr(hil, "hil_control_root", lambda: trial.folder)
            monkeypatch.setenv("LABCRAFT_DFU_PERMIT", "unused")
            with pytest.raises(hil.HilMachineBusy, match="Rack clearance"):
                with hil.hil_dfu_access("unused"):
                    pytest.fail("Unexpected DFU access")
        else:
            if fault == "geometry":
                peer.capture.collector.geometry = replace(geometry, store_id="other")
            if fault == "spent":
                inhibited.ServicePermit(owner.conn, owner.id, token)
            if fault == "wrong-child":
                clock.parent += 1
            with pytest.raises(ValueError, match="geometry|Invalid or spent"):
                service.Worker(owner.conn, grant, result, token, peer.capture, lambda: None)
            with pytest.raises(ValueError):
                inhibited.ServicePermit(owner.conn, owner.id, "wrong")
        assert not peer.port.writes
        assert token not in str(owner.conn.execute("SELECT * FROM inhibited_work_v1").fetchall())
