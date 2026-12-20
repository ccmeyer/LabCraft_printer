"""Adversarial offline checks from docs/hil_8a_session_checks.csv. No live dispatcher."""
from contextlib import closing
from copy import deepcopy
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import time

import pytest

from test_hil_batch import passive, take, work  # shared isolated fixtures
from tests.fakes.hil_batch import Bench
from tools import pi_hil_session as hil
from tools.qualification.hil import batch, batch_evidence as proof, batch_simulation as sim


def saved(result):
    return json.loads((Path(result["folder"]) / "session.json").read_bytes())


@pytest.mark.parametrize("options", [
    ["--execute"], ["--operator", "example"], ["--action", "attended-startup"],
    ["--repeat", "2"], ["--continue"], ["--script", "example.py"],
])
def test_s01_s17_cli_has_no_live_or_extra_slot(options):
    cmd = [sys.executable, "-B", "-m", "tools.qualification.hil", "simulate-session", "pressure-v1"]
    result = subprocess.run(cmd + options, capture_output=True, timeout=15)
    assert result.returncode == 2 and b"unrecognized arguments" in result.stderr


@pytest.mark.parametrize("field", ["pi_boot", "target", "store", "protected", "image", "checkout"])
def test_s02_changed_at_first_observer_never_installs(passive, monkeypatch, field):
    observe = Bench.observe

    def changed(self, folder, index):
        observe(self, folder, index)
        setattr(self, field, "other")

    monkeypatch.setattr(Bench, "observe", changed)
    result = passive()
    assert result["status"] == "failed" and result["downloads"] == result["resets"] == 0
    assert result["items"] == ["skipped", "skipped"] and result["recovery"] == "not needed"
    journal = hil.hil_lookup(Path(result["folder"]), saved(result)["grant"]["session"])
    assert journal["state"] == "closed" and not journal["requests"]


def test_s03_last_full_budget_tick_then_expiry(work, monkeypatch):
    owner, bound, _, _, now = work
    now[0] = 60
    batch.check_owner(owner.conn, bound, owner.clock(), batch.reserve(bound, "install"))
    monkeypatch.setattr(time, "time", lambda: -100000)
    now[0] += 0.000001
    with pytest.raises(ValueError):
        batch.check_owner(owner.conn, bound, owner.clock(), batch.reserve(bound, "install"))
    now[0] = 2100
    with pytest.raises(ValueError):
        batch.check_owner(owner.conn, bound, owner.clock())


@pytest.mark.parametrize("index", [1, 2])
def test_s04_s14_foreign_idle_receipt_denied_before_open(passive, monkeypatch, index):
    original = Bench.start

    def stale(self, bound, ordinal, **kwargs):
        result = original(self, bound, ordinal, **kwargs)
        if index == ordinal:
            # Both halves agree with one another but belong to another run.
            result["safe"]["run_id"] = result["idle"]["details"]["run_id"] = 333333333
        return result

    monkeypatch.setattr(Bench, "start", stale)
    result = passive()
    assert result["status"] == "failed" and result["items"][index - 1] == "skipped"
    assert not (Path(result["folder"]) / f"item-{index}" / "events.jsonl").exists()


def test_s05_owner_excludes_viewer_and_standalone_reset_during_handoff(passive, monkeypatch):
    observe = Bench.observe
    refused = []

    def competitor(self, folder, index):
        observe(self, folder, index)
        if index == 2:
            monkeypatch.setattr(hil, "hil_is_printer_host", lambda: True)
            monkeypatch.setattr(hil, "hil_control_root", lambda: folder.parent)
            monkeypatch.delenv("LABCRAFT_DFU_PERMIT", raising=False)
            for guard in (hil.hil_machine_lock(folder.parent), hil.hil_dfu_access()):
                with pytest.raises(hil.HilMachineBusy), guard:
                    pytest.fail("Other owner admitted")
                refused.append(index)
            raise RuntimeError("observer conflict")

    monkeypatch.setattr(Bench, "observe", competitor)
    result = passive()
    assert refused == [2, 2] and "observer conflict" in result["stop"]
    assert result["resets"] == 0 and result["recovery"] == "passed"


def test_s06_wrong_child_or_cloned_root_never_claims(work, tmp_path, monkeypatch):
    owner, bound, start, claim, _ = work
    monkeypatch.setattr(os, "getppid", os.getpid)
    token = batch.issue(owner, bound, claim, os.getpid(), start)
    with monkeypatch.context() as change:
        change.setattr(os, "getpid", lambda: -1)
        with pytest.raises(ValueError):
            batch.Permit(owner.conn, bound, claim, token, owner.clock)
    copy = tmp_path / "foreign" / "sessions.sqlite"
    copy.parent.mkdir()
    with closing(sqlite3.connect(copy)) as db:
        owner.conn.backup(db)
        with pytest.raises(ValueError):
            batch.Permit(db, bound, claim, token, owner.clock)
    batch.Permit(owner.conn, bound, claim, token, owner.clock).check()


def test_s07_lost_reply_reconciles_by_id_only(work, monkeypatch):
    owner, bound, start, claim, _ = work
    permit, _ = take(work, monkeypatch)
    writes = []
    permit.write(lambda: writes.append(1))
    with pytest.raises(ValueError):
        batch.issue(owner, bound, claim, os.getpid(), start)
    result = dict(status="passed", boot=start["boot"], claim=claim)
    batch.seal(owner, bound, claim, result)
    assert batch.receipt(owner.conn, claim) == result
    assert batch.receipt(owner.conn, claim) == result
    with pytest.raises(ValueError):
        batch.receipt(owner.conn, dict(claim, predecessor="different"))
    with pytest.raises(ValueError):
        batch.issue(owner, bound, claim, os.getpid(), start)
    assert writes == [1]


@pytest.mark.parametrize("field", ["plan_sha256", "check_revision", "commands", "action", "stages"])
def test_s08_drift_after_claim_fences_next_write(work, monkeypatch, field):
    permit, _ = take(work, monkeypatch)
    writes = []
    permit.write(lambda: writes.append(1))
    permit.bound["plan"]["items"][0][field] = "changed"
    with pytest.raises(ValueError):
        permit.write(lambda: writes.append(2))
    assert writes == [1]


@pytest.mark.parametrize("phase", ["setup", "action", "drain", "between", "reset", "export", "close"])
def test_s10_contact_loss_cannot_restart_or_extend(passive, monkeypatch, phase):
    observe, drain, start, restore = Bench.observe, Bench.drain, Bench.start, Bench.restore
    original_child, seal = sim._child, batch.seal
    fixture = []

    def lose(bench):
        bench.last_contact = time.monotonic() - 3.1

    def before(self, folder, index):
        observe(self, folder, index)
        if index == 1:
            fixture.append(self)
        if (index, phase) in ((1, "setup"), (2, "between")):
            lose(self)

    def action(owner, bound, bench, *args):
        if phase == "action":
            lose(bench)
        return original_child(owner, bound, bench, *args)

    def after(self, *args):
        row = drain(self, *args)
        if phase == "drain":
            lose(self)
        return row

    def restart(self, bound, index, **kwargs):
        row = start(self, bound, index, **kwargs)
        if index == 2 and phase == "reset":
            lose(self)
        return row

    def export(owner, bound, claim, result):
        seal(owner, bound, claim, result)
        if phase == "export" and claim["step"] == "item-2":
            lose(fixture[0])

    def release(self, bound):
        result = restore(self, bound)
        if phase == "close":
            lose(self)
        return result

    monkeypatch.setattr(Bench, "observe", before)
    monkeypatch.setattr(sim, "_child", action)
    monkeypatch.setattr(Bench, "drain", after)
    monkeypatch.setattr(Bench, "start", restart)
    monkeypatch.setattr(batch, "seal", export)
    monkeypatch.setattr(Bench, "restore", release)
    result = passive()
    assert result["status"] == "failed" and "contact" in result["stop"]
    assert result["downloads"] == (0 if phase == "setup" else 2)
    assert result["resets"] == int(phase in {"reset", "export", "close"})
    if phase not in ("export", "close"):
        assert result["items"][1] == "skipped"
    assert proof.replay_session(Path(result["folder"]))["status"] == "failed"


def test_s13_close_after_spend_commits_no_pulse(passive, monkeypatch):
    spend = batch.Permit.spend_reset

    def cancel(permit):
        spend(permit)
        path = Path(permit.db.execute("PRAGMA database_list").fetchone()[2])
        hil.hil_request_close(path.parent, permit.bound["session"])

    monkeypatch.setattr(batch.Permit, "spend_reset", cancel)
    result = passive()
    assert result["items"] == ["passed", "skipped"] and result["resets"] == 0
    assert result["recovery"] == "passed" and result["status"] == "failed"


@pytest.mark.parametrize("fault", ["no-ack", "stale", "busy", "no-bye"])
def test_s09_missing_service_proof_ends_batch(passive, monkeypatch, fault):
    child = sim._child

    def incomplete(owner, bound, bench, folder, *args):
        child(owner, bound, bench, folder, *args)
        path = folder / "events.jsonl"
        records = [json.loads(line) for line in path.read_bytes().splitlines()]
        raw = records[1]["raw"]
        if fault == "stale":
            raw["results"][0]["metrics"]["age0"] = 21
        elif fault == "busy":
            raw["aborted"] = True
        else:
            lost = "selftest_start_ack" if fault == "no-ack" else "goodbye_done"
            raw["host_checks"] = [c for c in raw["host_checks"] if c["name"] != lost]
        path.write_bytes(b"".join(json.dumps(r).encode() + b"\n" for r in records))

    monkeypatch.setattr(sim, "_child", incomplete)
    result = passive()
    assert result["resets"] == 0 and result["items"] == ["failed", "skipped"]
    assert result["stop"] and result["recovery"] == "passed"


@pytest.mark.parametrize("fault", ["short", "mixed", "overflow", "generation", "reader"])
def test_s11_invalid_capture_stops_first_item(passive, monkeypatch, fault):
    recording = Bench.recording

    def corrupt(self, *args):
        raw = recording(self, *args)
        if fault == "short":
            return raw.removesuffix(b"CLOSED\n")
        if fault == "mixed":
            return raw + raw
        if fault == "reader":
            return raw.replace(b"ttyUSB0", b"ttyUSB1")
        if fault == "generation":
            return raw.replace(b"generation=2", b"generation=1")
        return raw + b"x" * proof.MAX_CAPTURE

    monkeypatch.setattr(Bench, "recording", corrupt)
    result = passive()
    assert result["status"] == "failed" and result["resets"] == 0
    path = Path(result["folder"]) / "item-1" / "pressure-performance.log"
    assert path.exists() and path.stat().st_size <= proof.MAX_CAPTURE
    if fault == "short":
        assert not path.read_bytes().endswith(b"CLOSED\n")


@pytest.mark.parametrize("field", ["pending", "fault", "pressure", "valves", "clearance", "switches", "motion"])
def test_s12_no_reset_with_unresolved_physical_state(passive, monkeypatch, field):
    boundary = Bench.boundary

    def unknown(self):
        row = boundary(self)
        if self.downloads and self.observer is None:
            row[field] = "unknown"
        return row

    monkeypatch.setattr(Bench, "boundary", unknown)
    result = passive()
    assert result["downloads"] == 1 and result["resets"] == 0
    assert result["status"] == "failed" and result["recovery"] == "unverified"
    with pytest.raises(hil.HilMachineBusy):
        hil.hil_require_idle(Path(result["folder"]))


def test_s13_reset_and_download_tokens_are_disjoint(work, monkeypatch, tmp_path):
    owner, bound, _, claim, _ = work
    take(work, monkeypatch)
    first = dict(status="passed", boot=40, claim=claim)
    batch.seal(owner, bound, claim, first)
    reset = batch.binding(bound, "reset-only", 40, first)
    token = batch.issue(owner, bound, reset, os.getpid(), first)
    image = tmp_path / "fake.bin"
    image.write_bytes(b"fixture")
    flash = owner.dfu_permit("candidate-1", image, sha256(image.read_bytes()).hexdigest(), strict=True)
    with pytest.raises(ValueError):
        batch.Permit(owner.conn, bound, reset, flash, owner.clock, reset=True)
    monkeypatch.setattr(hil, "hil_is_printer_host", lambda: True)
    monkeypatch.setattr(hil, "hil_control_root", lambda: tmp_path)
    monkeypatch.setenv("LABCRAFT_DFU_PERMIT", token)
    with pytest.raises(hil.HilMachineBusy), hil.hil_dfu_access(image):
        pytest.fail("Reset crossed into the download path")
    monkeypatch.setenv("LABCRAFT_DFU_PERMIT", flash)
    with pytest.raises(hil.HilMachineBusy), hil.hil_dfu_access():
        pytest.fail("Download crossed into the reset path")
    assert owner.conn.execute("SELECT used FROM dfu_permits").fetchone() == (0,)


@pytest.fixture(scope="module")
def pressure_session():
    result = sim.simulate_session("pressure-v1")
    assert result["status"] == "passed", result
    return Path(result["folder"]), saved(result)


@pytest.mark.parametrize(("key", "value"), [
    ("drop_total", 200), ("drop_remain", 1), ("Tar_print", 2293), ("Tar_refuel", 2075),
])
def test_s14_s18_no_normalizing_carryover(pressure_session, key, value):
    from tools.qualification.hil import attended

    folder, report = pressure_session
    trial = attended.select(report["grant"]["plan"]["items"][1]["action"])
    events = [json.loads(r) for r in (folder / "item-2" / "events.jsonl").read_bytes().splitlines()[1:]]
    trial.confirm(events)
    for event in events:
        if event["case"] == "initial" and key in event:
            event[key] = value
    with pytest.raises(ValueError):
        trial.confirm(events)


@pytest.mark.parametrize("fault", ["release-boot", "release-role", "review", "duration", "skip"])
def test_s15_s20_no_promoted_pass(pressure_session, fault):
    folder, original = pressure_session
    changed = deepcopy(original)
    if fault == "release-boot":
        release = changed["recovery"]
        release["boot"] = changed["reset"]["boot"]
        next(row for row in release["safe"]["results"] if row["test_id"] == 1041)["metrics"]["boot"] = release["boot"]
    elif fault == "release-role":
        changed["recovery"]["final_status"] = "development"
    elif fault == "duration":
        changed["elapsed_s"] = 0.001
    else:
        changed["items"][0]["status"] = fault
    with pytest.raises(ValueError):
        proof.verify(folder, changed)
    assert "speedup" not in proof.replay_session(folder)


@pytest.mark.parametrize("phase", ["lost-reply", "readback", "process", "protected"])
def test_s16_never_retry_or_clear_unverified_close(passive, monkeypatch, phase):
    restore = Bench.restore

    def interrupt(self, bound):
        row = restore(self, bound)
        if phase == "lost-reply":
            raise TimeoutError("restore reply lost")
        if phase == "readback":
            row["readback"] = "wrong"
        elif phase == "process":
            self.children = 1
        else:
            self.protected = "changed"
        return row

    monkeypatch.setattr(Bench, "restore", interrupt)
    result = passive()
    root = Path(result["folder"])
    assert result["status"] == "failed" and result["items"] == ["passed", "passed"]
    assert result["downloads"] == 2 and result["recovery"] == "unverified"
    session = saved(result)["grant"]["session"]
    receipt = hil.hil_lookup(root, session)
    assert receipt["state"] == "recovery-required"
    assert [r["id"] for r in receipt["requests"]] == ["candidate-1", "close"]
    assert hil.hil_request_close(root, session) == receipt


@pytest.mark.parametrize("change", ["request", "kind", "deadline", "receipt", "source"])
def test_s19_replay_rechecks_journal(pressure_session, tmp_path, change):
    folder, report = pressure_session
    copy = tmp_path / "copy"
    shutil.copytree(folder, copy)
    assert proof.replay_session(copy)["status"] == "passed"
    if change == "source":
        other = dict(report, source="synthetic-hil-session-v2")
        (copy / "session.json").write_text(json.dumps(other))
    else:
        with closing(sqlite3.connect(copy / "sessions.sqlite")) as db, db:
            db.execute({
                "request": "UPDATE simulated_work_v1 SET request='other' WHERE step='reset-only'",
                "kind": "UPDATE requests SET kind='candidate' WHERE id='close'",
                "deadline": "UPDATE simulated_work_v1 SET deadline=0 WHERE step='item-2'",
                "receipt": "UPDATE simulated_work_v1 SET receipt='{}' WHERE step='item-1'",
            }[change])
    assert proof.replay_session(copy)["status"] == "failed"
    assert proof.replay_session(folder)["status"] == "passed"


def test_s10_revoke_child_mid_session_before_reset(passive, monkeypatch):
    beat = batch.heartbeat
    called = []

    def revoke(owner, claim):
        beat(owner, claim)
        folder = Path(owner.conn.execute("PRAGMA database_list").fetchone()[2]).parent
        hil.hil_request_close(folder, owner.id)
        called.append(claim["step"])

    monkeypatch.setattr(batch, "heartbeat", revoke)
    result = passive()
    assert called == ["item-1"] and result["resets"] == 0
    assert result["items"] == ["failed", "skipped"] and result["recovery"] == "passed"
    assert saved(result)["recovery"]["boundary"]["children"] == "none"


def test_s11_lost_reader_after_claim_blocks_second_test(passive, monkeypatch):
    original = batch.issue

    def interrupt(owner, bound, claim, worker, predecessor):
        token = original(owner, bound, claim, worker, predecessor)
        folder = Path(owner.conn.execute("PRAGMA database_list").fetchone()[2]).parent
        (folder / "item-1" / "pressure-performance.log").write_bytes(b"lost reader\n")
        return token

    monkeypatch.setattr(batch, "issue", interrupt)
    result = passive()
    assert result["status"] == "failed" and result["resets"] == 0
    assert result["items"] == ["failed", "skipped"] and "Observer lost" in result["stop"]


def test_s16_unknown_activation_is_quarantined(passive, monkeypatch):
    def lost(*args):
        raise TimeoutError("no installation reply")

    monkeypatch.setattr(Bench, "start", lost)
    result = passive()
    assert result["downloads"] == 0 and result["recovery"] == "unverified"
    assert result["items"] == ["skipped", "skipped"] and "installation reply" in result["stop"]
    with pytest.raises(hil.HilMachineBusy):
        hil.hil_require_idle(Path(result["folder"]))
