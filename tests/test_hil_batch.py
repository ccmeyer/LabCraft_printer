"""HIL-8B exercises the offline path only. No device discovery or live grants."""
from contextlib import closing
import json
import os
from pathlib import Path
import shutil
import sqlite3
from uuid import uuid4

import pytest

from tests.fakes.hil_batch import Bench
from tools import pi_hil_session as hil
from tools.qualification.hil import batch, batch_evidence as proof, batch_simulation as sim


@pytest.fixture(scope="module", params=batch.PROFILES)
def success(request):
    result = sim.simulate_session(request.param)
    assert result["status"] == "passed", result
    root = Path(result["folder"])
    return root, json.loads((root / "session.json").read_bytes())


def test_one_owner_two_fresh_boots_and_one_close(success):
    root, report = success
    one, two = report["items"]
    assert report["downloads"] == 2 and report["resets"] == 1
    assert one["boot"] + 1 == two["boot"] == report["reset"]["boot"]
    assert one["claim"]["request"] != two["claim"]["request"]
    assert report["reset"]["claim"]["predecessor"] == batch.digest(one)
    assert two["claim"]["predecessor"] == batch.digest(report["reset"])
    assert "readback" not in report["reset"]
    assert report["recovery"]["readback"] == batch.RELEASE[1]
    assert [s["status"] for s in (one, two)] == ["passed", "passed"]
    assert proof.replay_session(root)["status"] == "passed"
    assert "token" not in json.dumps(report)
    if report["grant"]["plan"]["pairs"]:
        assert len(one["runs"]) == len(two["runs"]) == 3
        assert two["assessment"]["observed"]["perf"]["starts"] == [200, 200]
        assert one["assessment"]["observed"]["perf"]["starts"] == [0, 0]
    else:
        assert len(one["runs"]) == len(two["runs"]) == 6
    hil.hil_require_idle(root)


def test_replay_rejects_swapped_or_missing_members(success, tmp_path):
    root, report = success
    copy = tmp_path / "replay"
    shutil.copytree(root, copy)
    first = copy / "item-1"
    second = copy / "item-2"
    for name in ("events.jsonl", "pressure-performance.log"):
        original = (second / name).read_bytes()
        (second / name).write_bytes((first / name).read_bytes())
        assert proof.replay_session(copy)["status"] == "failed"
        (second / name).write_bytes(original)
    assert proof.replay_session(copy)["status"] == "passed"
    with closing(sqlite3.connect(copy / "sessions.sqlite")) as db, db:
        db.execute("UPDATE requests SET receipt='{}' WHERE id='close'")
    assert proof.replay_session(copy)["status"] == "failed"
    shutil.copyfile(root / "sessions.sqlite", copy / "sessions.sqlite")
    (copy / "session.json").write_text(json.dumps(dict(report, status="failed")))
    assert proof.replay_session(copy)["status"] == "failed"
    assert proof.replay_session(tmp_path)["status"] == "failed"


@pytest.mark.parametrize("fault", ["disabled", "extra", "order", "operator", "image", "stamp", "timeout"])
def test_frozen_preview(fault):
    if fault == "disabled":
        with pytest.raises(ValueError):
            batch.preview("cycle")
        return
    bound = batch.grant("pressure-v1", str(uuid4()), 0)
    assert batch.reserve(bound, "install") == 2040
    plan = bound["plan"]
    if fault == "extra":
        plan["items"].append(plan["items"][0])
    elif fault == "order":
        plan["items"].reverse()
    elif fault == "operator":
        del bound["operator"]
    elif fault == "timeout":
        plan["items"][0]["seconds"] += 1
    else:
        plan[fault] = "substitution"
    with pytest.raises(ValueError):
        batch.validate(bound)


@pytest.fixture
def work(tmp_path):
    now = [0.0]
    bound = batch.grant("pressure-v1", str(uuid4()), now[0])
    with hil.PiHilSession.open(tmp_path, bound["session"], bound, boot=bound["boot"],
                               clock=lambda: now[0], duration=2700, reserve=600,
                               recovery_binding={"release": batch.RELEASE}) as owner:
        batch.initialize(owner)
        start = owner.execute("candidate-1", "candidate", bound["candidates"][0],
                              lambda: dict(status="passed", boot=40), timeout_s=340)
        claim = batch.binding(bound, "item-1", 40, start)
        yield owner, bound, start, claim, now


def take(work, monkeypatch):
    owner, bound, start, claim, _ = work
    monkeypatch.setattr(os, "getppid", os.getpid)
    token = batch.issue(owner, bound, claim, os.getpid(), start)
    return batch.Permit(owner.conn, bound, claim, token, owner.clock), token


@pytest.mark.parametrize("fault", ["third", "early", "other-request", "boot", "time", "candidate"])
def test_order_and_reserve_before_issue(work, fault):
    owner, bound, start, claim, now = work
    if fault == "third":
        claim["step"] = "item-3"
    elif fault == "early":
        claim = batch.binding(bound, "item-2", 40, start)
    elif fault == "other-request":
        claim["request"] = str(uuid4())
    elif fault == "boot":
        owner.boot = "other"
    elif fault == "time":
        now[0] = 400.001
    else:
        with pytest.raises(RuntimeError):
            owner.execute("candidate-2", "candidate", bound["candidates"][0], pytest.fail, timeout_s=340)
        return
    with pytest.raises(ValueError):
        batch.issue(owner, bound, claim, os.getpid(), start)
    assert not owner.conn.execute("SELECT 1 FROM simulated_work_v1").fetchall()


@pytest.mark.parametrize("fault", ["timeout", "cancel", "revoked", "expired", "parent"])
def test_no_write_after_loss(work, monkeypatch, tmp_path, fault):
    owner, bound, start, claim, now = work
    permit, token = take(work, monkeypatch)
    with pytest.raises(ValueError):
        batch.Permit(owner.conn, bound, claim, token, owner.clock)
    with pytest.raises(ValueError):
        batch.issue(owner, bound, claim, os.getpid(), start)
    writes = []
    permit.write(lambda: writes.append(1))
    if fault == "timeout":
        now[0] += 3
        with pytest.raises(ValueError):
            batch.heartbeat(owner, claim)
    elif fault == "cancel":
        hil.hil_request_close(tmp_path, owner.id)
    elif fault == "revoked":
        batch.seal(owner, bound, claim, dict(status="passed", boot=40))
    elif fault == "expired":
        now[0] = 2100
    else:
        monkeypatch.setattr(os, "getppid", lambda: -1)
    with pytest.raises(ValueError):
        permit.write(lambda: writes.append(2))
    assert writes == [1]


def test_reset_is_not_an_app_or_flash_permit(work, monkeypatch):
    owner, bound, start, claim, _ = work
    take(work, monkeypatch)
    first = dict(status="passed", boot=40)
    batch.seal(owner, bound, claim, first)
    reset = batch.binding(bound, "reset-only", 40, first)
    token = batch.issue(owner, bound, reset, os.getpid(), first)
    with pytest.raises(ValueError):
        batch.Permit(owner.conn, bound, reset, token, owner.clock)
    permit = batch.Permit(owner.conn, bound, reset, token, owner.clock, reset=True)
    with pytest.raises(ValueError):
        permit.write(pytest.fail)
    with pytest.raises(ValueError):
        batch.Permit(owner.conn, bound, reset, token, owner.clock, reset=True)
    with pytest.raises(ValueError):
        batch.issue(owner, bound, reset, os.getpid(), first)
    permit.spend_reset()
    with pytest.raises(ValueError):
        permit.spend_reset()
    assert owner.conn.execute("SELECT count(*) FROM dfu_permits").fetchone() == (0,)


@pytest.fixture
def passive(monkeypatch):
    # Skip the drain wait only for injected failures, keeping both positive runs real.
    original = Bench.drain

    def drain(self, *args):
        with monkeypatch.context() as patch:
            patch.setattr(sim.time, "sleep", lambda _: None)
            evidence = original(self, *args)
        evidence["drain_ms"] = 1100
        evidence["capture_ms"] += 1100
        return evidence
    monkeypatch.setattr(Bench, "drain", drain)
    return lambda: sim.simulate_session("passive-v1")


@pytest.mark.parametrize("failure", ["reader", "active", "standstill", "review", "lost", "ambiguous", "changed"])
def test_no_reset_or_second_test_without_proof(passive, monkeypatch, failure):
    original = Bench.drain

    def mutate(self, *args):
        row = original(self, *args)
        if failure == "reader":
            row["observer"] = "other"
        elif failure == "active":
            row["boundary"]["drives"] = "active"
        elif failure == "standstill":
            self.stationary = False
        elif failure == "lost":
            raise OSError("disk full")
        elif failure == "ambiguous":
            row["safe"]["summary"]["passed"] = 29
        elif failure == "changed":
            self.target = "unknown"
        return row
    if failure == "review":
        original_log = Bench.recording
        monkeypatch.setattr(Bench, "recording", lambda *a: original_log(*a).replace(b"minimum=14000", b"minimum=11999"))
    monkeypatch.setattr(Bench, "drain", mutate)
    result = passive()
    assert result["status"] == "failed" and result["resets"] == 0
    assert result["items"] == ["review" if failure == "review" else "failed", "skipped"]
    blocked = failure in ("standstill", "changed")
    assert result["downloads"] == (1 if blocked else 2)
    assert result["recovery"] == ("unverified" if blocked else "passed")
    if blocked:
        with pytest.raises(hil.HilMachineBusy):
            hil.hil_require_idle(Path(result["folder"]))


@pytest.mark.parametrize("failure", ["same", "skipped", "wrapped", "idle", "crash", "stamp", "uncertain"])
def test_bad_reset_cannot_launch_item_two(passive, monkeypatch, failure):
    original = Bench.start

    def bad(self, bound, index, **kwargs):
        row = original(self, bound, index, **kwargs)
        if index == 2:
            if failure == "uncertain":
                raise TimeoutError("lost reset reply")
            if failure == "idle":
                row["idle"]["details"]["wait_us"] = 1000000
            elif failure == "crash":
                row["safe"]["crash_pending"] = True
            elif failure == "stamp":
                next(r for r in row["safe"]["results"] if r["test_id"] == 1006)["metrics"]["build_epoch"] = "old"
            else:
                row["boot"] = {"same": 41, "skipped": 43, "wrapped": 0}[failure]
                next(r for r in row["safe"]["results"] if r["test_id"] == 1041)["metrics"]["boot"] = row["boot"]
        return row
    monkeypatch.setattr(Bench, "start", bad)
    result = passive()
    assert result["resets"] == 1 and result["downloads"] == 2
    assert result["items"] == ["passed", "skipped"]
    assert result["status"] == "failed" and result["recovery"] == "passed"


def test_failed_restore_keeps_custody(passive, monkeypatch):
    original = Bench.restore

    def bad(self, *args):
        row = original(self, *args)
        row["safe"]["summary"]["passed"] = 29
        return row
    monkeypatch.setattr(Bench, "restore", bad)
    result = passive()
    assert result["items"] == ["passed", "passed"] and result["downloads"] == 2
    assert result["recovery"] == "unverified" and result["status"] == "failed"
    with pytest.raises(hil.HilMachineBusy):
        hil.hil_require_idle(Path(result["folder"]))


def test_late_evidence_loss_stops_before_reset(passive, monkeypatch):
    original = Bench.observe

    def replace(self, folder, index):
        original(self, folder, index)
        if index == 2:
            previous = folder.parent / "item-1" / "pressure-performance.log"
            previous.write_bytes(previous.read_bytes().removesuffix(b"CLOSED\n"))

    monkeypatch.setattr(Bench, "observe", replace)
    result = passive()
    assert result["resets"] == 0 and result["status"] == "failed"
    assert result["items"] == ["passed", "skipped"]
    assert result["recovery"] == "passed"


def test_close_after_first_item_admits_only_restoration(passive, monkeypatch):
    original = Bench.observe

    def cancel(self, folder, index):
        original(self, folder, index)
        if index == 2:
            header = (folder.parent / "item-1" / "events.jsonl").read_bytes().splitlines()[0]
            hil.hil_request_close(folder.parent, json.loads(header)["session"])

    monkeypatch.setattr(Bench, "observe", cancel)
    result = passive()
    assert result["resets"] == 0 and result["status"] == "failed"
    assert result["items"] == ["passed", "skipped"]
    assert result["downloads"] == 2 and result["recovery"] == "passed"


def test_refuse_unverified_initial_boot(passive, monkeypatch):
    original = Bench.start

    def wrong(self, *args):
        receipt = original(self, *args)
        receipt["readback"] = "different"
        return receipt

    monkeypatch.setattr(Bench, "start", wrong)
    result = passive()
    assert result["items"] == ["skipped", "skipped"]
    assert result["resets"] == 0 and result["recovery"] == "passed"


def test_preflight_refusal_has_no_activity(passive, monkeypatch):
    def conflict(*args):
        raise RuntimeError("occupied")

    monkeypatch.setattr(Bench, "preflight", conflict)
    result = passive()
    assert result["status"] == "failed" and "occupied" in result["stop"]
    assert result["downloads"] == result["resets"] == 0
    assert result["recovery"] == "not needed"
