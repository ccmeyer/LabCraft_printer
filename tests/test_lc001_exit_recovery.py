"""Exercise the exit-only recovery against a temporary real Pi session journal."""
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import subprocess
from types import SimpleNamespace

import pytest

from tools import pi_hil_session as hil, recover_lc001_exit as x


@pytest.fixture
def example(tmp_path, monkeypatch):
    root = tmp_path.resolve()
    session = root / "firmware-sessions" / x.ORIGINAL
    session.mkdir(parents=True)
    key = x.ORIGINAL
    for k, value in dict(ROOT=root, CONTROL=root / "hil-control", SESSION=session).items():
        monkeypatch.setattr(x, k, value)
    for filename in ("release", "log", "safe", "roundtrip.json"):
        (session / filename).write_bytes(filename.encode())
    release = ["source", x.sha(session / "release")]
    monkeypatch.setattr(x, "RELEASE", release)
    payload = dict(machine_id="LC-001", flash_transaction_id=key, state_revision=728, source_commit="source")
    for name, filename in (("artifact", "release"), ("flash_evidence", "log"), ("safe_evidence", "safe")):
        payload[name + "_path"] = str(session / filename)
        payload[name + "_sha256"] = x.sha(session / filename)
    state = SimpleNamespace(sha256=x.RELEASED_STATE, payload=payload, role="released")
    def validate(path):
        return {"result_count": 30, "run_id": 1, "report_sha256": x.sha(path)}
    checks = dict(status="passed", safe_validation={"result_count": 30, "run_id": 1})
    stages = [dict(**checks, artifact_sha256="candidate", rom_identity=dict(predecessor_sha256=release[1], devnum=1)),
              dict(**checks, artifact_sha256=release[1], rom_identity=dict(predecessor_sha256="candidate", devnum=2),
                   log_sha256=payload["flash_evidence_sha256"], collector_evidence={"sha256": payload["safe_evidence_sha256"]})]
    report = dict(status="failed", stages=stages, final_evidence_verified=True, final_firmware_role="released",
                  firmware_state_after={"sha256": x.RELEASED_STATE}, postflight={"processes": []},
                  preflight={"workflow_config_canonical_sha256": x.CONFIG_SHA}, bench_entry={"result": {"locked": True}},
                  report_sha256=x.sha(session / "roundtrip.json"), bench_exit_error="Device holder or failed fuser inventory")
    clock = lambda: 100.
    monkeypatch.setattr(hil, "hil_clock", clock)
    with hil.PiHilSession.open(x.CONTROL, key, dict(candidates=[], max_attempts=0, restore_on_close=True),
                               boot=x.BOOT, clock=clock, duration=900, reserve=90, recovery_binding=x.binding()) as owner:
        with owner.conn as db:
            db.execute("CREATE TABLE inhibited_work_v1(session TEXT, step TEXT, state TEXT)")
            db.executemany("INSERT INTO inhibited_work_v1 VALUES(?,?,?)",
                           [(key, "item-1", "complete"), (key, "reset-only", "spent")])
            for name, kind, s in zip(("candidate-1", "close"), ("candidate", "restore"), stages):
                rom = s["rom_identity"]
                db.execute("INSERT INTO requests VALUES(?,?,?,'binding','complete',?,12,14)",
                           (key, name, kind, json.dumps(s)))
                db.execute("INSERT INTO dfu_permits VALUES(?,?,?,'path',?,1,1,'STM32FxSTM32','3-1')",
                           (key, name, name, s["artifact_sha256"]))
                db.execute("INSERT INTO lc001_readbacks VALUES(?,?,?,?,?,NULL)",
                           (key, name, rom["predecessor_sha256"], rom["predecessor_sha256"], rom["devnum"]))
        owner.finish(report, verified=False)
    original = hil.hil_lookup(x.CONTROL, key)
    monkeypatch.setattr(x, "JOURNAL", hil.hil_digest(original))
    events = []
    def bench(action):
        events.append(action)
        if action == "status":
            return {"locked": True}
        assert action == "leave" and hil.hil_lookup(x.CONTROL, key)["state"] == "reconciled"
        with pytest.raises(hil.HilMachineBusy), hil.hil_machine_lock(x.CONTROL):
            pytest.fail("exclusive lock lost")
        return dict(restored=True, released_state_sha256=x.RELEASED_STATE)
    monkeypatch.setattr(x, "bench", bench)
    monkeypatch.setattr(x, "machine", lambda h: events.append("machine"))
    monkeypatch.setattr(x, "devices_free", lambda: events.append("holders"))
    monkeypatch.setattr(x, "run", lambda *a, **kw: pytest.fail("unexpected process"))
    with closing(sqlite3.connect(x.CONTROL / "sessions.sqlite")) as db:
        proof = x.inspect(hil, db, lambda path: state, validate)
    events.clear()
    return SimpleNamespace(state=state, events=events, session=session, report=report,
                           go=lambda: x.recover(hil, lambda path: state, validate, proof), validate=validate)


def test_verified_exit_preserves_failed_session_and_has_no_device_requests(example):
    outcome = example.go()
    assert outcome["access_restored"] and outcome["phase"] == "exit-verified"
    assert example.events == ["machine", "status", "holders", "leave", "machine", "holders"]
    first, close = (hil.hil_lookup(x.CONTROL, k) for k in (x.ORIGINAL, x.RECOVERY))
    assert first["state"] == "reconciled" and first["report"] == example.report
    assert close["state"] == "closed" and close["requests"] == [] and close["report"] == outcome
    with pytest.raises(RuntimeError):
        example.go()
    assert example.events.count("leave") == 1


@pytest.mark.parametrize("fault", ["session", "artifact", "flash_evidence", "safe_evidence", "roundtrip",
                                   "report", "tag", "state", "revision", "changed-under-lock", "safe"])
def test_refuse_changed_proofs(example, fault, monkeypatch):
    row = example.state.payload
    if fault in ("artifact", "flash_evidence", "safe_evidence"):
        Path(row[fault + "_path"]).write_text("modified")
    elif fault == "session":
        row["flash_transaction_id"] = x.RECOVERY
    elif fault == "roundtrip":
        (example.session / "roundtrip.json").write_text("modified")
    elif fault == "report":
        monkeypatch.setattr(x, "JOURNAL", "0"*64)
    elif fault == "tag":
        row["source_commit"] = "other"
    elif fault == "state":
        example.state.role = "development"
    elif fault == "revision":
        row["state_revision"] += 1
    elif fault == "changed-under-lock":
        monkeypatch.setattr(x, "bench", lambda action: {"locked": False})
    else:
        with pytest.raises(ValueError):
            x.release_proof(example.report, example.state, lambda path: dict(result_count=29))
        return
    with pytest.raises(ValueError):
        example.go()
    assert "leave" not in example.events
    assert hil.hil_lookup(x.CONTROL, x.ORIGINAL)["state"] == "recovery-required"


@pytest.mark.parametrize("change", [
    "UPDATE requests SET state='started' WHERE id='close'",
    "UPDATE requests SET receipt='{}' WHERE id='close'",
    "UPDATE lc001_readbacks SET refusal='unverified'",
    "UPDATE dfu_permits SET usb_path='4-2'",
    "UPDATE inhibited_work_v1 SET state='pending'",
    "UPDATE sessions SET close_requested=1",
    "UPDATE sessions SET boot='other'",
    "UPDATE sessions SET state='closed'",
    "INSERT INTO sessions SELECT 'other',binding,boot,expires,state,recovery,can_close,close_requested,report FROM sessions",
])
def test_refuse_journal_changes(example, change):
    with closing(sqlite3.connect(x.CONTROL / "sessions.sqlite")) as db, db:
        db.execute(change)
    with pytest.raises((ValueError, RuntimeError)):
        example.go()
    assert "leave" not in example.events


@pytest.mark.parametrize("fault", ["busy", "unknown", "error", "postflight"])
def test_uncertain_exit_blocks_apps(example, monkeypatch, fault):
    original = x.bench
    def bench(action):
        if action == "leave":
            if fault == "error":
                raise RuntimeError("leave failed")
            if fault == "unknown":
                return {"restored": True, "released_state_sha256": "other"}
        return original(action)
    def scan():
        if fault == "busy" or (fault == "postflight" and "leave" in example.events):
            raise RuntimeError("busy")
    monkeypatch.setattr(x, "bench", bench)
    monkeypatch.setattr(x, "devices_free", scan)
    with pytest.raises((RuntimeError, ValueError)):
        example.go()
    assert hil.hil_lookup(x.CONTROL, x.ORIGINAL)["report"] == example.report
    assert hil.hil_lookup(x.CONTROL, x.RECOVERY)["requests"] == []
    with pytest.raises(hil.HilMachineBusy):
        hil.hil_require_idle(x.CONTROL)


@pytest.mark.parametrize("code,stdout,stderr", [(1,b"",b""), (1,b"",b"warning"), (0,b"22",b""), (2,b"",b"")])
def test_holder_check(monkeypatch, code, stdout, stderr):
    def run(command, *, check):
        assert command == ["/usr/bin/sudo","-n","/usr/bin/fuser",*x.NODES,"/dev/ttyUSB0"] and not check
        return subprocess.CompletedProcess(command, code, stdout, stderr)
    monkeypatch.setattr(x, "run", run)
    if code == 1 and not stderr:
        x.devices_free()
    else:
        with pytest.raises(ValueError):
            x.devices_free()
