"""Offline checks for the single Water Y Home failure. No serial, SSH or Pi data."""
from contextlib import closing
from pathlib import Path
import json
import sqlite3
import sys
from uuid import uuid4

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import pi_development_firmware as fw
import pi_hil_session as hil

SID = hil.FIXTURE_STOP
RELEASE = ["a" * 40, "b" * 64]
IMAGE = "c" * 64
BOOT = "test-boot"


@pytest.fixture
def case(tmp_path, monkeypatch):
    root = tmp_path / "hil"
    root.mkdir()
    req = dict(operator="test", action="restore-released", windows_transaction_id=str(uuid4()),
               bench_mode=True, motion_recovery=True, fixture_recovery=True, fixture_report=hil.FIXTURE_REPORT,
               recovery_of=SID, attended_confirmation=hil.FIXTURE_CONFIRM, port="/dev/fake",
               expected_commit="1" * 40, development_artifact_sha256=IMAGE)
    grant = dict(request=req, candidates=[[req["expected_commit"], IMAGE]], restore_on_close=True, max_attempts=1)
    prompt = dict(source="chat-readiness", session=SID, authority="setup", nonce="nonce")
    answer = dict(source="chat-readiness", challenge=hil.hil_digest(prompt), operator="test", authority="setup")
    water = dict(state="current", clearance="unconfirmed", stop="",
                 uart=[dict(node=[1, 2, 3])], work_grant=dict(request=dict(operator="test", port=req["port"])))
    water["work_grant"]["setup"] = dict(answer=answer, nonce="nonce")
    report = dict(attended_d04=water, status="failed", final_firmware_role="development", stages=[dict(status="passed")])
    recovery = dict(release=RELEASE)
    with closing(sqlite3.connect(root / "sessions.sqlite")) as db, db:
        db.executescript("""
            CREATE TABLE sessions(id PRIMARY KEY,binding,boot,expires,state,recovery,can_close,close_requested DEFAULT 0,report);
            CREATE TABLE requests(session,id,kind,binding,state,receipt,started,completed);
            CREATE TABLE dfu_permits(session,request,token,path,sha,strict,used,serial,usb_path);
            CREATE TABLE lc001_readbacks(session,request,expected,observed,devnum,refusal);
            CREATE TABLE inhibited_work_v1(session,step,request,token,parent,worker,binding,deadline,state,receipt);
            CREATE TABLE hil_rack_hold_v1(session,binding,clearance);
            CREATE TABLE d04_confirmation_v1(session,stage,prompt,decision);
        """)
        db.execute("INSERT INTO sessions VALUES(?,?,?,?,?,?,?,?,?)",
                   (SID,"grant",BOOT,4000,"recovery-required",hil.hil_digest(recovery),1,0,json.dumps(report)))
        db.execute("INSERT INTO requests VALUES(?,'candidate-1','candidate','image','complete','{}',0,1)",(SID,))
        db.execute("INSERT INTO dfu_permits VALUES(?,'candidate-1','token','path',?,1,1,'serial','3-1')",(SID,IMAGE))
        db.execute("INSERT INTO lc001_readbacks VALUES(?,'candidate-1','ok','ok',1,NULL)",(SID,))
        db.execute("INSERT INTO inhibited_work_v1 VALUES(?,'item-1','request','token',99999997,99999998,'binding',1,'claimed',NULL)",(SID,))
        db.execute("INSERT INTO hil_rack_hold_v1 VALUES(?,'binding',NULL)",(SID,))
        db.execute("INSERT INTO d04_confirmation_v1 VALUES(?,'fixture',?,?)", (SID,json.dumps(prompt),json.dumps(answer)))
        for name in ("inhibited_contact_v1","lc001_watchdog_v1"):
            db.execute(f"CREATE TABLE {name}(session)")
            db.execute(f"INSERT INTO {name} VALUES(?)",(SID,))
        rows = {t: db.execute(f"SELECT * FROM {t}").fetchone()
                for t, in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        monkeypatch.setattr(hil, "FIXTURE_ROWS", hil.hil_digest(rows))
        db.execute("CREATE TABLE d04_fixture_inspection_v1(session PRIMARY KEY,recovery UNIQUE,receipt)")
        db.execute("INSERT INTO d04_fixture_inspection_v1 VALUES('old','release','prior')")
        db.execute("INSERT INTO sessions(id,state) VALUES('old','reconciled'),('release','closed')")
        db.execute("UPDATE sessions SET rowid=9 WHERE id=?", (SID,))
        monkeypatch.setattr(hil,"PRIOR_INSPECTION",hil.hil_digest([("old","release","prior")]))
    custody = dict(boot=BOOT,state="current",uart=dict(boot_id=BOOT,node=[1,2,3],port=req["port"],idle=True,reservation=SID))
    args = dict(root=root,session_id=req["windows_transaction_id"],grant=grant,boot=BOOT,clock=lambda:100.,
                duration=1500,reserve=600,recovery_binding=recovery,recovery_only=True,fixture_custody=custody)
    return args


def test_recovery_only_and_interrupt(case):
    with hil.PiHilSession.open(**case) as owner:
        assert owner.previous_sessions == [SID] and owner.recovery_only
        with pytest.raises(RuntimeError):
            owner.execute("candidate-1","candidate",owner.candidates[0],lambda:pytest.fail("candidate"),timeout_s=1)
        owner.finish(dict(status="failed"),verified=False)
    with pytest.raises(hil.HilMachineBusy):
        hil.hil_require_idle(case["root"])
    with pytest.raises(hil.HilMachineBusy, match="Incomplete"):
        with hil.PiHilSession.open(**dict(case,session_id=str(uuid4()),fixture_custody=None)):
            pytest.fail("admitted second recovery")


def test_reconcile_preserves_failed_report(case):
    with hil.PiHilSession.open(**case) as owner:
        assert owner.conn.execute("SELECT receipt FROM d04_fixture_inspection_v1 WHERE session='old'").fetchone()==("prior",)
        assert owner.conn.execute("SELECT state FROM inhibited_work_v1").fetchone() == ("interrupted",)
        assert owner.conn.execute("SELECT clearance FROM hil_rack_hold_v1").fetchone()[0]
        owner.finish(dict(status="passed",final_firmware_role="released"),verified=True)
    old = hil.hil_lookup(case["root"],SID)
    assert old["state"]=="reconciled" and old["report"]["status"]=="failed"
    hil.hil_require_idle(case["root"])


@pytest.mark.parametrize("fault",[
    "operator","confirmation","boot","reserve","recovery","other","wrong session","wrong UART","missing custody",
    "state","idle","wrong release","answer","transfer","later","extra","worker","missing readback","more work",
    "report","prior clearance","stale owner","interruption","unexpected recipe","busy","prior inspection","no chat",
])
def test_refuse_and_retain_hold(case,fault,monkeypatch):
    r=case["grant"]["request"]
    custody=case["fixture_custody"]
    db_path=case["root"]/"sessions.sqlite"
    sql={
        "answer":"UPDATE d04_confirmation_v1 SET decision='yes'",
        "prior inspection":"UPDATE d04_fixture_inspection_v1 SET receipt='other'",
        "no chat":"UPDATE d04_confirmation_v1 SET decision=NULL",
        "later":"UPDATE d04_confirmation_v1 SET stage='loaded'",
        "worker":"UPDATE inhibited_work_v1 SET state='stopped'",
        "missing readback":"DELETE FROM lc001_readbacks",
        "more work":"INSERT INTO requests SELECT * FROM requests",
        "report":"UPDATE sessions SET report='{}'",
        "prior clearance":"UPDATE hil_rack_hold_v1 SET clearance='prior'",
        "stale owner":"UPDATE sessions SET close_requested=1",
        "extra":"INSERT INTO sessions(id,state) VALUES('other','closed')",
        "transfer":"CREATE TABLE d04_transfer_v1 AS SELECT session FROM d04_confirmation_v1",
        "interruption":"CREATE TRIGGER interrupted BEFORE INSERT ON sessions BEGIN SELECT RAISE(ABORT,'test'); END",
    }
    if fault in sql:
        with closing(sqlite3.connect(db_path)) as db,db:
            db.execute(sql[fault])
    elif fault=="operator": r["operator"]="other"
    elif fault=="confirmation": r["attended_confirmation"]=""
    elif fault=="recovery": case["recovery_only"]=False
    elif fault=="reserve": case["reserve"]=400
    elif fault=="wrong session": r["recovery_of"]=str(uuid4())
    elif fault=="other": r["action"]="attended-d04"
    elif fault=="boot": case["boot"]="other"
    elif fault=="wrong UART": custody["uart"]["node"]=[1,2,4]
    elif fault=="missing custody": case["fixture_custody"]=None
    elif fault=="state": custody["state"]="different"
    elif fault=="idle": custody["uart"]["idle"]=False
    elif fault=="wrong release": case["recovery_binding"]=dict(release=["other","other"])
    elif fault=="unexpected recipe": r["d04"]={}
    elif fault=="busy":
        original=hil.os.stat
        monkeypatch.setattr(hil.os,"stat",lambda p,*a,**kw: None if p=="/proc/99999997" else original(p,*a,**kw))
    else: pytest.fail(fault)
    with pytest.raises((RuntimeError,sqlite3.IntegrityError)):
        with hil.PiHilSession.open(**case):
            pytest.fail("unexpected admission")
    with closing(sqlite3.connect(db_path)) as db:
        assert db.execute("SELECT clearance FROM hil_rack_hold_v1").fetchone()[0] == ("prior" if fault=="prior clearance" else None)
        assert not db.execute("SELECT 1 FROM d04_fixture_inspection_v1 WHERE session=?", (SID,)).fetchone()
        assert not db.execute("SELECT 1 FROM sessions WHERE id=?",(case["session_id"],)).fetchone()


@pytest.mark.parametrize("change", [dict(action="attended-d04"),dict(motion_recovery=False),
                                   dict(fixture_report="0"*64),dict(recovery_of=str(uuid4())),
                                   dict(attended_confirmation=""),dict(bench_mode=False)])
def test_remote_scope_refusal_before_custody(case,change):
    env={"__name__":"offline"}
    exec(fw.REMOTE_FIRMWARE_ROUNDTRIP,env)
    env.update(hil_control_root=lambda:case["root"],bench_control=lambda *a:pytest.fail("bench access"),
               water_recovery_custody=lambda *a:pytest.fail("custody"))
    with pytest.raises(ValueError):
        env["firmware_session"](dict(case["grant"]["request"],**change))
