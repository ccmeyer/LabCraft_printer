"""Offline two-slot protocol. No serial, GPIO, DFU, SSH or live grant issuer."""
from contextlib import contextmanager
import json
import math
import os
from pathlib import Path
import secrets
from uuid import UUID, uuid5

from tools import hil_pilot_contract as contract
from tools.pi_hil_session import hil_digest as digest
from .. import app_pressure_report as pressure, production_service as service
from . import attended

POWERED = "powered-v1"
POWERED_V2 = "powered-v2"
POWERED_PROFILES = (POWERED, POWERED_V2)
PROFILES = ("pressure-v1", "passive-v1", *POWERED_PROFILES)
RELEASE = ["v1.3.1", "ff40b46ff1a3273d6996bfafda04fea0f5971feac3563eef0468a900fc08fb45"]
INSTALL, RESTORE, RESET, MAXIMUM = 340, 340, 340, 2700
RECOVERY = contract.PILOT_RECOVERY_RESERVE_S
ORDER = ("item-1", "reset-only", "item-2")
SOURCE = "synthetic-hil-session-v1"


def require(ok, message):
    if not ok:
        raise ValueError(message)


def preview(profile):
    require(__debug__ and profile in PROFILES, "Unknown or disabled simulation profile")
    if profile in POWERED_PROFILES:
        from .powered import configure
        return configure(preview("pressure-v1"), profile)
    active = profile == "pressure-v1"
    if active:
        items = [dict(attended.select(action).preview(), action=action, mode="simulation", seconds=680)
                 for action in (pressure.STARTUP, pressure.SUSTAINED)]
        require([x["commands"] for x in items] == [15, 10], "Command budget changed")
    else:
        items = [dict(case=service.SUITE, checks=list(service.CASES), seconds=490) for _ in range(2)]
    return dict(source=SOURCE, authority="offline only", profile=profile,
                target="synthetic LC-001 USB 3-1", machine=contract.LC001_MACHINE_UUID,
                fixture="dry vacuum and open air" if active else "inhibited passive",
                image=contract.HIL6E_V3_IMAGE, stamp=contract.HIL6E_V3_STAMP, recorder=3,
                release=RELEASE.copy(), items=items, pairs=200 if active else 0,
                analyzer="batch-v1", install_s=INSTALL, reset_s=RESET, restore_s=RESTORE,
                reset="synthetic application boot only", max_resets=1,
                maximum_s=MAXIMUM, reserve_s=RECOVERY)


def grant(profile, session, started):
    plan = preview(profile)
    return dict(plan=plan, session=str(UUID(session)), started=started, operator="simulation",
                boot="simulated-pi-boot", store="synthetic-store", protected="unchanged",
                candidates=[[SOURCE, plan["image"]]], max_attempts=1, restore_on_close=True)


def validate(bound):
    expected = grant(bound["plan"]["profile"], bound["session"], bound["started"])
    require(digest(bound) == digest(expected), "Changed session plan or preflight")


def reserve(bound, step):
    plan = bound["plan"]
    a, b = plan["items"]
    transition = plan["reset_s"] + b["seconds"]
    handoff = plan.get("handoff_s", 0) + transition
    return {"install": plan["install_s"] + a["seconds"] + handoff,
            ORDER[0]: a["seconds"] + handoff, "handoff": handoff,
            ORDER[1]: transition, ORDER[2]: b["seconds"]}[step]


def binding(bound, step, boot, predecessor):
    """The original verified installation stays the same across the boundary."""
    validate(bound)
    require(step in ORDER and type(boot) is int and 0 < boot < 2**32, "Invalid slot or boot")
    request = str(uuid5(UUID(bound["session"]), step))
    return dict(session=bound["session"], approval=digest(bound), step=step, request=request,
                boot=boot, predecessor=digest(predecessor))


def check_owner(db, bound, now, needed=0):
    row = db.execute("SELECT binding,boot,state,close_requested,expires FROM sessions WHERE id=?",
                     (bound["session"],)).fetchone()
    start = bound["started"]
    require(row and row[:4] == (digest(bound), bound["boot"], "open", 0)
            and math.isfinite(now) and start <= now < min(row[4], start + MAXIMUM) - RECOVERY
            and now + needed <= min(row[4], start + MAXIMUM) - RECOVERY,
            "Session changed, closed or recovery time reserved")


@contextmanager
def locked(db):
    with db:
        db.execute("BEGIN IMMEDIATE")
        yield


def initialize(owner):
    # Keep the original single-app table and flash request namespace untouched.
    with owner.conn:
        owner.conn.execute("""CREATE TABLE IF NOT EXISTS simulated_work_v1 (
            session TEXT, step TEXT, request TEXT UNIQUE, binding TEXT NOT NULL,
            token TEXT UNIQUE, parent INTEGER, worker INTEGER, deadline REAL,
            heartbeat REAL, state TEXT, receipt TEXT, PRIMARY KEY(session,step))""")


def receipt(db, claim):
    """Reconcile only the exact completed request. Never turn a lookup into a retry."""
    row = db.execute("""SELECT receipt FROM simulated_work_v1
        WHERE session=? AND step=? AND request=? AND binding=? AND state='complete'""",
        (claim["session"], claim["step"], claim["request"], digest(claim))).fetchone()
    require(row, "Missing, changed or uncertain request")
    result = json.loads(row[0])
    require(digest(result["claim"]) == digest(claim), "Wrong work receipt")
    return result


def token_binding(db, token):
    # Copying a journal must permit offline replay only, even before a child claims it.
    path = next(path for _, name, path in db.execute("PRAGMA database_list") if name == "main")
    require(path, "Missing owner journal path")
    return digest([str(Path(path).resolve()), token])


def issue(owner, bound, claim, worker, predecessor):
    """Reserve the entire slot before giving the child its one-use secret."""
    db, step = owner.conn, claim["step"]
    require(owner.id == bound["session"] and owner.boot == bound["boot"]
            and owner.reserve == RECOVERY and not owner.recovery_only, "Wrong owner")
    require(digest(claim) == digest(binding(bound, step, claim["boot"], predecessor)), "Invalid request identity")
    i = ORDER.index(step)
    require(i != 1 or claim["boot"] < 0xffffffff, "Cannot verify a wrapped reset")
    token = secrets.token_hex(32)
    with locked(db):
        now = owner.clock()
        check_owner(db, bound, now, reserve(bound, step))
        rows = db.execute("SELECT step,state,receipt FROM simulated_work_v1 WHERE session=? ORDER BY rowid",
                          (owner.id,)).fetchall()
        require([(s, state) for s, state, _ in rows] == [(s, "complete") for s in ORDER[:i]],
                "Out of order, spent or uncertain slot")
        installs = db.execute("SELECT id,state,binding,receipt FROM requests WHERE session=?",
                              (owner.id,)).fetchall()
        require(len(installs) == 1 and installs[0][:3] ==
                ("candidate-1", "complete", digest(bound["candidates"][0])), "Unverified installation")
        previous = json.loads(rows[-1][2] if rows else installs[0][3])
        require(previous["status"] == "passed" and digest(previous) == claim["predecessor"]
                and previous["boot"] == claim["boot"], "Predecessor has no bound pass")
        plan = bound["plan"]
        duration = plan["reset_s"] if i == 1 else plan["items"][i // 2]["seconds"]
        db.execute("INSERT INTO simulated_work_v1 VALUES(?,?,?,?,?,?,?,?,?,'issued',NULL)",
                   (owner.id, step, claim["request"], digest(claim), token_binding(db, token),
                    os.getpid(), worker, now + duration, now))
    return token


class Permit:
    """Only for simulated peers. No token is valid in the live app or DFU tables."""

    def __init__(self, db, bound, claim, token, clock, *, reset=False):
        validate(bound)
        step = claim["step"]
        require(step in ORDER and reset == (step == ORDER[1])
                and claim["approval"] == digest(bound) and claim["session"] == bound["session"],
                "Wrong permit purpose")
        self.db, self.bound, self.clock = db, bound, clock
        self.key = (bound["session"], step, digest(claim), token_binding(db, token),
                    os.getpid() if reset else os.getppid(), os.getpid())
        item = bound["plan"]["items"][int(step == ORDER[2])]
        if not reset and "action" in item:
            trial = attended.select(item["action"])
            self.binding = dict(suite=pressure.SUITE, action=item["action"], hil=trial.identity())
        with locked(db):
            cur = db.execute("""UPDATE simulated_work_v1 SET state='claimed'
                WHERE session=? AND step=? AND binding=? AND token=? AND parent=? AND worker=?
                AND state='issued'""", self.key)
            require(cur.rowcount == 1, "Missing, foreign or spent claim")
            self.check()

    def check(self, *, spent=False):
        parent = os.getpid() if self.key[1] == ORDER[1] else os.getppid()
        require((parent, os.getpid()) == self.key[-2:], "Changed worker or parent")
        row = self.db.execute("""SELECT heartbeat,deadline FROM simulated_work_v1
            WHERE session=? AND step=? AND binding=? AND token=? AND parent=? AND worker=?
            AND state=?""", (*self.key, "spent" if spent else "claimed")).fetchone()
        now = self.clock()
        check_owner(self.db, self.bound, now)
        require(row and 0 <= now - row[0] < 3 and now < row[1], "Stale or revoked worker")
        plan = self.bound["plan"]
        if plan["profile"] in POWERED_PROFILES and self.key[1] != ORDER[1]:
            require(now < row[1] - (plan["items"][0]["seconds"] - plan["app_s"]),
                    "App runtime exhausted, leave time for closure")

    def spend_reset(self):
        """Commit consumption before the simulated pulse. No retries after a lost reply."""
        require(self.key[1] == ORDER[1], "Only a reset claim can authorize a restart")
        with locked(self.db):
            self.check()
            self.db.execute("""UPDATE simulated_work_v1 SET state='spent'
                WHERE session=? AND step=? AND binding=? AND token=? AND parent=? AND worker=?""", self.key)

    def write(self, send):
        require(self.key[1] != ORDER[1], "Reset cannot send application commands")
        with locked(self.db):
            self.check()
            send()


def heartbeat(owner, claim):
    with locked(owner.conn):
        now = owner.clock()
        cur = owner.conn.execute("""UPDATE simulated_work_v1 SET heartbeat=?
            WHERE session=? AND binding=? AND state IN ('issued','claimed')
            AND heartbeat<=? AND heartbeat>? AND deadline>?""",
            (now, owner.id, digest(claim), now, now - 3, now))
        require(cur.rowcount == 1, "Worker heartbeat expired")


def seal(owner, bound, claim, result):
    with locked(owner.conn):
        now = owner.clock()
        check_owner(owner.conn, bound, now)
        expected = "spent" if claim["step"] == ORDER[1] else "claimed"
        cur = owner.conn.execute("""UPDATE simulated_work_v1 SET state='complete',receipt=?
            WHERE session=? AND binding=? AND state=? AND deadline>?
            AND heartbeat<=? AND heartbeat>?""",
            (json.dumps(result, allow_nan=False), owner.id, digest(claim), expected, now, now, now - 3))
        require(cur.rowcount == 1, "Cannot seal expired or uncertain work")
