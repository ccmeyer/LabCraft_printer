"""Pi-local HIL exclusion and durable, at-most-once SAFE session requests."""

from contextlib import contextmanager, closing
import hashlib
import json
import os
from pathlib import Path
import secrets
import sqlite3
import subprocess
import sys
import time
from typing import NamedTuple
from uuid import UUID

HIL_IDLE = object()
HIL_PRODUCTION_CHECKOUT = Path("/home/labcraft/LabCraft_printer")


class HilMachineBusy(RuntimeError):
    """An existing owner or unsettled firmware prevents a new hardware user."""


def hil_is_printer_host():
    return sys.platform == "linux" and HIL_PRODUCTION_CHECKOUT.parent.is_dir()


class HilDfuPermit(NamedTuple):
    db: sqlite3.Connection
    session: str
    request: str
    strict: bool
    kind: str
    digest: str
    preimage: str | None = None
    watchdog: bool = False

    def check_watchdog_grant(self):
        """Check the same live pair before reads and again inside download admission."""
        from tools.hil_pilot_contract import INHIBITED_RELEASE, PILOT_RECOVERY_RESERVE_S, monitored_images
        row = self.db.execute("""SELECT s.boot,s.expires,h.contact FROM sessions s
            JOIN inhibited_contact_v1 h ON s.id=h.session
            JOIN lc001_watchdog_v1 w ON s.id=w.session AND s.binding=w.approval
            JOIN lc001_readbacks r ON s.id=r.session AND w.request=r.request
            JOIN dfu_permits p ON (p.session,p.request)=(r.session,r.request)
            JOIN requests q ON q.session=s.id AND q.id=w.request AND q.kind='candidate' AND q.state='started'
            WHERE s.id=? AND w.request=? AND s.state='open' AND s.close_requested=0
            AND p.sha=? AND p.used=1 AND p.strict=1 AND p.serial IS NULL
            AND r.expected=r.observed AND r.expected=? AND r.refusal IS NULL""",
            (self.session, self.request, self.digest, self.preimage)).fetchone()
        now = hil_clock()
        if (not self.watchdog or not self.strict or self.kind != "candidate" or self.request != "candidate-1"
                or self.digest not in monitored_images() or self.preimage != INHIBITED_RELEASE
                or not row or row[0] != hil_boot_id() or row[2] is None
                or not 0 <= now - row[2] < 3 or not now < row[1] - PILOT_RECOVERY_RESERVE_S):
            raise HilMachineBusy("Missing, stale or revoked watchdog option grant")
        return row[0]

    def record_watchdog(self, proof):
        with self.db:
            updated = self.db.execute("""UPDATE lc001_watchdog_v1 SET evidence=?
                WHERE session=? AND request=? AND evidence IS NULL""",
                (json.dumps(proof, sort_keys=True, allow_nan=False), self.session, self.request))
            if updated.rowcount != 1:
                raise HilMachineBusy("Missing or spent watchdog observation slot")

    def previous_target(self):
        return self.db.execute("SELECT serial,usb_path FROM dfu_permits "
                               "WHERE session=? AND serial IS NOT NULL LIMIT 1", (self.session,)).fetchone()

    def previous_devnum(self):
        row = self.db.execute("SELECT devnum FROM lc001_readbacks WHERE session=? AND devnum IS NOT NULL "
                              "ORDER BY rowid DESC LIMIT 1", (self.session,)).fetchone()
        return row[0] if row else None

    def reject_target(self, reason):
        with self.db:
            self.db.execute("UPDATE lc001_readbacks SET refusal=? WHERE session=? AND request=?",
                            (str(reason), self.session, self.request))

    def record_readback(self, digest, devnum):
        if digest != self.preimage or type(devnum) is not int or not 1 <= devnum <= 127:
            raise HilMachineBusy("Missing the expected installed bytes or USB enumeration")
        with self.db:
            updated = self.db.execute("UPDATE lc001_readbacks SET observed=?,devnum=? WHERE session=? AND request=? "
                                      "AND observed IS NULL AND refusal IS NULL", (digest, devnum, self.session, self.request))
            if updated.rowcount != 1:
                raise HilMachineBusy("Readback already recorded or refused")

    def admit_download(self, image, target):
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            state, closing, expiry, boot = self.db.execute(
                "SELECT state,close_requested,expires,boot FROM sessions WHERE id=?", (self.session,)).fetchone()
            expected_state = "closing" if self.kind == "restore" else "open"
            if (boot != hil_boot_id() or hil_clock() >= expiry or state != expected_state
                    or (self.kind == "candidate" and closing)
                    or hashlib.sha256(image.read_bytes()).hexdigest() != self.digest):
                raise HilMachineBusy("DFU authorization or image changed before download")
            if self.watchdog:
                from tools.hil_pilot_contract import check_watchdog_option
                boot = self.check_watchdog_grant()
                row = self.db.execute("""SELECT w.evidence,r.devnum FROM lc001_watchdog_v1 w
                    JOIN lc001_readbacks r USING(session,request) WHERE session=? AND request=?""",
                    (self.session, self.request)).fetchone()
                if not row or not row[0] or target != ("STM32FxSTM32", "3-1"):
                    raise HilMachineBusy("Missing watchdog observation or wrong target")
                check_watchdog_option(json.loads(row[0]), self.session, boot, row[1], self.digest, self.preimage)
            if self.strict:
                previous = self.previous_target()
                if target is None or (previous and previous != target):
                    raise HilMachineBusy("ROM DFU serial or physical USB port changed during the grant")
                if self.preimage is not None:
                    verified = self.db.execute("SELECT 1 FROM lc001_readbacks WHERE session=? AND request=? "
                                               "AND observed=expected AND refusal IS NULL",
                                               (self.session, self.request)).fetchone()
                    if not verified:
                        raise HilMachineBusy("Missing verified predecessor before download")
                admitted = self.db.execute("UPDATE dfu_permits SET serial=?,usb_path=? WHERE session=? AND request=? "
                                           "AND serial IS NULL", (*target, self.session, self.request))
                if admitted.rowcount != 1:
                    raise HilMachineBusy("Download already admitted for this request")


@contextmanager
def hil_dfu_access(image=None):
    """Serialize standalone GPIO/DFU, or redeem the owner's one-use exact-image permit."""
    token = os.environ.get("LABCRAFT_DFU_PERMIT")
    if not hil_is_printer_host():
        if token is not None:
            raise HilMachineBusy("Supervised DFU requires the dedicated printer")
        yield None
        return
    root = hil_control_root()
    if token is None:
        with hil_machine_lock(root, shared=True):
            hil_require_idle(root)
            yield None
        return
    if image is None:
        raise HilMachineBusy("A stage permit cannot authorize a standalone reset")
    with closing(sqlite3.connect((root / "sessions.sqlite").as_uri() + "?mode=rw", uri=True)) as db:
        with db:
            db.execute("BEGIN IMMEDIATE")
            _require_rack_clear(db)
            row = db.execute("""SELECT p.session,p.request,p.path,p.sha,p.strict,s.boot,s.expires,
                s.state,s.close_requested,r.kind,r.state FROM dfu_permits p
                JOIN sessions s ON s.id=p.session JOIN requests r ON r.session=p.session AND r.id=p.request
                WHERE p.token=? AND p.used=0""", (hil_digest(token),)).fetchone()
            path = Path(image)
            if (row is None or not path.is_absolute() or path.resolve() != Path(row[2])
                    or row[5] != hil_boot_id() or hil_clock() >= row[6] or row[10] != "started"
                    or (row[7], row[9]) not in {("open", "candidate"), ("closing", "restore")}
                    or (row[9] == "candidate" and row[8])
                    or hashlib.sha256(path.read_bytes()).hexdigest() != row[3]):
                raise HilMachineBusy("DFU permit is stale, consumed or bound to another operation")
            db.execute("UPDATE dfu_permits SET used=1 WHERE session=? AND request=?", row[:2])
        preimage = None
        if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='lc001_readbacks'").fetchone():
            preimage = db.execute("SELECT expected FROM lc001_readbacks WHERE session=? AND request=?", row[:2]).fetchone()
        # The marker is inside the already verified one-use token. A missing
        # readback row must never downgrade this operation to generic DFU.
        watchdog = token.startswith("wdg1.")
        if watchdog and (not row[4] or row[9] != "candidate" or not preimage):
            raise HilMachineBusy("Missing wired watchdog prerequisite")
        yield HilDfuPermit(db, row[0], row[1], bool(row[4]), row[9], row[3], preimage[0] if preimage else None,
                           watchdog)


def hil_boot_id():
    return Path("/proc/sys/kernel/random/boot_id").read_text().strip()


def start_hil_owner(source, encoded_request, errors):
    """Send the trusted worker over a private pipe and detach it from the SSH process."""
    detach = ({"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW}
              if os.name == "nt" else {"start_new_session": True})
    child = subprocess.Popen([sys.executable, "-B", "-", encoded_request, "owner"], stdin=subprocess.PIPE,
                             stdout=subprocess.DEVNULL, stderr=errors, close_fds=True, **detach)
    with child.stdin:
        child.stdin.write(source.encode("utf-8"))
    return child


def hil_control_root():
    # One lock per dedicated Pi. Request paths, checkout, port and SSH account
    # must never be able to select another lock for the same device.
    return Path("/home/labcraft/.local/share/LabCraft/LabCraft Printer/development-workflow/hil-control")


def hil_clock():
    # CLOCK_BOOTTIME includes suspend. The owner compares only within one boot.
    return time.clock_gettime(time.CLOCK_BOOTTIME)


def hil_digest(value):
    raw = json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    return hashlib.sha256(raw).hexdigest()


# One interrupted Water session. Y Home failed before first Open.
# Fingerprints cover the original Windows receipt and the nine complete Pi rows.
FIXTURE_STOP = "faf7bfef-377f-434d-84ee-4654d1432e15"
FIXTURE_REPORT = "1a05639a99d4d55ca261c56084b0f0ee8e9acec0f24db20dac14e1fa53915379"
FIXTURE_ROWS = "0523520678da81bafe68f707b394d4c1d1259f3f9e29306af09e56dcd00bc5f6"
PRIOR_INSPECTION = "0a2c91b67ce58d0e36fb1d99425a1e5825f1c0a71ac6c895bc22968a878ff0d9"
FIXTURE_CONFIRM = ("I confirm LC-001 is stopped, drives inhibited, Water head in slot 1, gripper empty "
                   "and clear, pressure ambient, reset and venting safe. I authorize v1.3.1 restoration and SAFE only")


def hil_fixture_inspection(conn, grant, boot, recovery, custody):
    """Commit the inspection and retire the old claim only with the new recovery owner."""
    req = grant["request"]
    if (not conn.in_transaction or req.get("recovery_of") != FIXTURE_STOP
            or req.get("action") != "restore-released" or req.get("bench_mode") is not True
            or req.get("motion_recovery") is not True or req.get("fixture_recovery") is not True
            or req.get("attended_confirmation") != FIXTURE_CONFIRM
            or grant["restore_on_close"] is not True or grant["max_attempts"] != 1):
        raise HilMachineBusy("Expected attended Water fixture restoration only")
    tables = ("sessions", "requests", "dfu_permits", "lc001_readbacks", "lc001_watchdog_v1",
              "inhibited_contact_v1", "inhibited_work_v1", "hil_rack_hold_v1", "d04_confirmation_v1")
    rows = {}
    for table in tables:
        key = "id" if table == "sessions" else "session"
        matches = conn.execute(f"SELECT * FROM {table} WHERE {key}=?", (FIXTURE_STOP,)).fetchall()
        if len(matches) != 1:
            raise HilMachineBusy("Missing or extra Water work")
        rows[table], = matches
    if (hil_digest(rows) != FIXTURE_ROWS or rows["sessions"][2] != boot
            or rows["sessions"][5] != hil_digest(recovery)
            or conn.execute("SELECT id FROM sessions ORDER BY rowid DESC LIMIT 1").fetchone() != (FIXTURE_STOP,)
            or conn.execute("SELECT id FROM sessions WHERE state NOT IN ('closed','reconciled')").fetchall() != [(FIXTURE_STOP,)]
            or rows["d04_confirmation_v1"][1] != "fixture" or not rows["d04_confirmation_v1"][3]
            or rows["inhibited_work_v1"][8:] != ("claimed", None)
            or rows["hil_rack_hold_v1"][2] is not None):
        raise HilMachineBusy("Changed Water Home stop or recovery binding")
    for name, in conn.execute("SELECT name FROM sqlite_master WHERE type='table'"):
        if name not in tables:
            quoted = '"' + name.replace('"', '""') + '"'
            if (any(r[1].lower() == "session" for r in conn.execute(f"PRAGMA table_info({quoted})"))
                    and conn.execute(f"SELECT 1 FROM {quoted} WHERE session=?", (FIXTURE_STOP,)).fetchone()):
                raise HilMachineBusy("Additional Water session activity")
    report = json.loads(rows["sessions"][-1])
    water = report["attended_d04"]
    prompt, answer = map(json.loads, rows["d04_confirmation_v1"][2:])
    if (prompt.get("source") != "chat-readiness" or prompt["session"] != FIXTURE_STOP
            or answer != dict(source="chat-readiness", challenge=hil_digest(prompt),
                              operator=req["operator"], authority=prompt["authority"])
            or water["work_grant"]["setup"] != dict(answer=answer, nonce=prompt["nonce"])
            or "recording" in water or "retired" in water):
        raise HilMachineBusy("Different Water setup or later activity")
    original = water["work_grant"]["request"]
    # Every path, printer, release, operator, controller and artifact must still match.
    same = {k: v for k, v in original.items() if k not in
            ("action", "attended_d04_id", "d04", "pilot_candidates", "pilot_expires_utc", "windows_transaction_id")}
    if (any(req.get(k) != value for k, value in same.items()) or "pilot_candidates" in req
            or "d04" in req or water["stop"] != "" or water["clearance"] != "unconfirmed"
            or report["final_firmware_role"] != "development" or len(report["stages"]) != 1
            or report["stages"][0]["status"] != "passed" or report["status"] != "failed"):
        raise HilMachineBusy("Different installation or interrupted Water request")
    for pid in rows["inhibited_work_v1"][4:6]:
        try:
            os.stat(f"/proc/{pid}")
        except FileNotFoundError:
            continue
        raise HilMachineBusy("Original Water process still present")
    uart = custody["uart"]
    if (custody["boot"] != boot or custody["state"] != water["state"]
            or uart != dict(boot_id=boot, idle=True, node=water["uart"][-1]["node"],
                            port=original["port"], reservation=FIXTURE_STOP)):
        raise HilMachineBusy("Changed Water custody, firmware or UART")
    receipt = dict(session=FIXTURE_STOP, grant=hil_digest(grant), snapshot=FIXTURE_ROWS,
                   recovery=req["windows_transaction_id"], operator=req["operator"], custody=custody)
    # The first inspection already exists and belongs to a different, closed recovery.
    if (not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='d04_fixture_inspection_v1'").fetchone()
            or hil_digest(conn.execute("SELECT * FROM d04_fixture_inspection_v1").fetchall()) != PRIOR_INSPECTION):
        raise HilMachineBusy("Missing or changed prior Water inspection")
    conn.execute("INSERT INTO d04_fixture_inspection_v1 VALUES(?,?,?)",
                 (FIXTURE_STOP, receipt["recovery"], json.dumps(receipt, sort_keys=True)))
    retired = conn.execute("""UPDATE inhibited_work_v1 SET state='interrupted'
        WHERE session=? AND state='claimed' AND receipt IS NULL""", (FIXTURE_STOP,))
    clear = conn.execute("UPDATE hil_rack_hold_v1 SET clearance=? WHERE session=? AND clearance IS NULL",
                         (hil_digest(receipt), FIXTURE_STOP))
    if retired.rowcount != 1 or clear.rowcount != 1:
        raise HilMachineBusy("Water inspection already spent")


def _require_rack_clear(db):
    """An image match alone cannot resolve an interrupted rack transfer."""
    if (db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='hil_rack_hold_v1'").fetchone()
            and db.execute("SELECT 1 FROM hil_rack_hold_v1 WHERE clearance IS NULL LIMIT 1").fetchone()):
        raise HilMachineBusy("Rack clearance unresolved. Stop for operator inspection before reset or recovery.")


def hil_require_bench_release(db, reservation, transaction):
    """Recheck the durable rack hold even during the owner's closing window."""
    with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True)) as conn:
        conn.execute("BEGIN")
        _require_rack_clear(conn)
        rack = conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='hil_rack_hold_v1'").fetchone()
        for key, state in conn.execute("SELECT id,state FROM sessions WHERE state NOT IN ('closed','reconciled')"):
            if key != reservation:
                raise HilMachineBusy("Other HIL session or recovery is outstanding")
            requests = conn.execute("SELECT kind,state FROM requests WHERE session=?", (key,)).fetchall()
            held = rack and conn.execute("SELECT 1 FROM hil_rack_hold_v1 WHERE session=?", (key,)).fetchone()
            if state == "open" and not requests and not held:
                continue
            if state == "closing" and (not held or (transaction == key and ("restore", "complete") in requests)):
                continue
            raise HilMachineBusy("HIL session or rack recovery is outstanding")


def hil_require_idle(root):
    db = root / "sessions.sqlite"
    if db.exists():
        with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True)) as conn:
            _require_rack_clear(conn)
            if conn.execute("SELECT 1 FROM sessions WHERE state NOT IN ('closed','reconciled') LIMIT 1").fetchone():
                raise HilMachineBusy("a HIL session or its recovery remains outstanding")


@contextmanager
def hil_machine_lock(root, *, shared=False):
    """HIL owns an exclusive kernel lock. Existing desktop and updater lifetimes may overlap."""
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    with closing(sqlite3.connect(root / "machine.lock", timeout=0, isolation_level=None)) as lock:
        try:
            # An exclusive transaction in WAL mode would still admit readers.
            if lock.execute("PRAGMA journal_mode").fetchone()[0] != "delete":
                raise RuntimeError("unexpected HIL lock database journal mode")
            lock.execute("BEGIN" if shared else "BEGIN EXCLUSIVE")
            if shared:
                lock.execute("SELECT count(*) FROM sqlite_master").fetchone()
        except sqlite3.OperationalError as exc:
            if exc.sqlite_errorcode in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
                raise HilMachineBusy("Pi HIL machine is occupied") from exc
            raise
        yield


@contextmanager
def hil_production_guard(checkout):
    # On the printer, changing the working tree or updater target cannot
    # change which machine a process might open.
    target = Path(checkout).resolve()
    if not hil_is_printer_host() and target != HIL_PRODUCTION_CHECKOUT and HIL_PRODUCTION_CHECKOUT not in target.parents:
        yield
        return
    root = hil_control_root()
    with hil_machine_lock(root, shared=True):
        hil_require_idle(root)
        yield


def hil_lookup(root, session_id):
    """Read a durable receipt without creating a file, acquiring custody or dispatching."""
    session_id = str(UUID(session_id))
    db = root / "sessions.sqlite"
    if not db.is_file():
        return {"session_id": session_id, "state": "unknown"}
    with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True)) as conn:
        conn.execute("BEGIN")
        if not conn.execute("SELECT 1 FROM sqlite_master WHERE name='sessions'").fetchone():
            return {"session_id": session_id, "state": "unknown"}
        row = conn.execute("SELECT state,report,binding,boot,expires,close_requested FROM sessions WHERE id=?",
                           (session_id,)).fetchone()
        if row is None:
            return {"session_id": session_id, "state": "unknown"}
        requests = [dict(id=k, stage=kind, state=s, started_boottime_s=start, completed_boottime_s=end)
                    for k, kind, s, start, end in conn.execute(
            "SELECT id,kind,state,started,completed FROM requests WHERE session=? ORDER BY rowid", (session_id,))]
        return {"session_id": session_id, "state": row[0], "requests": requests,
                "report": json.loads(row[1]) if row[1] else None, "request_digest": row[2],
                "boot_id": row[3], "expires_at_boottime_s": row[4], "close_requested": bool(row[5])}


def hil_request_close(root, session_id):
    """Signal the current owner. A retry only sets the same flag, even during rollback."""
    receipt = hil_lookup(root, session_id)
    if receipt["state"] == "unknown":
        return receipt
    with closing(sqlite3.connect((root / "sessions.sqlite").as_uri() + "?mode=rw", uri=True)) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        campaign = None
        if conn.execute("SELECT 1 FROM sqlite_master WHERE name='comparison_legs'").fetchone():
            campaign = conn.execute("SELECT campaign FROM comparison_legs WHERE session=?", (receipt["session_id"],)).fetchone()
        if campaign:
            conn.execute("UPDATE sessions SET close_requested=1 WHERE id IN "
                         "(SELECT session FROM comparison_legs WHERE campaign=?)", campaign)
        elif receipt["state"] == "open":
            if not conn.execute("SELECT can_close FROM sessions WHERE id=?", (receipt["session_id"],)).fetchone()[0]:
                raise RuntimeError("attended activation requires its separate released restoration")
            conn.execute("UPDATE sessions SET close_requested=1 WHERE id=? AND state='open'", (receipt["session_id"],))
    return hil_lookup(root, session_id)


class PiHilSession:
    """Used only while holding the fixed machine lock. Journal commits precede I/O."""

    def __init__(self, conn, session_id, boot, clock, expires, reserve):
        self.conn = conn
        self.id = session_id
        self.boot = boot
        self.clock = clock
        self.expires = expires
        self.reserve = reserve
        self.inhibited_grant = None

    @classmethod
    @contextmanager
    def open(cls, root, session_id, grant, *, boot, clock, duration, reserve,
             recovery_binding, recovery_only=False, fixture_custody=None):
        session_id = str(UUID(session_id))
        if not boot or not 0 < reserve < duration <= 2700:
            raise ValueError("invalid boot witness or session time budget")
        started = clock()
        with hil_machine_lock(root), closing(sqlite3.connect(root / "sessions.sqlite")) as conn:
            acquired = clock()
            conn.execute("PRAGMA synchronous=FULL")
            with conn:
                conn.execute("""CREATE TABLE IF NOT EXISTS sessions (
                    id TEXT PRIMARY KEY, binding TEXT NOT NULL, boot TEXT NOT NULL,
                    expires REAL NOT NULL, state TEXT NOT NULL, recovery TEXT NOT NULL,
                    can_close INTEGER NOT NULL, close_requested INTEGER NOT NULL DEFAULT 0, report TEXT)""")
                conn.execute("""CREATE TABLE IF NOT EXISTS requests (
                    session TEXT NOT NULL, id TEXT NOT NULL, kind TEXT NOT NULL,
                    binding TEXT NOT NULL, state TEXT NOT NULL, receipt TEXT, started REAL NOT NULL, completed REAL,
                    PRIMARY KEY(session,id))""")
                conn.execute("""CREATE TABLE IF NOT EXISTS dfu_permits (
                    session TEXT NOT NULL, request TEXT NOT NULL, token TEXT NOT NULL UNIQUE,
                    path TEXT NOT NULL, sha TEXT NOT NULL, strict INTEGER NOT NULL, used INTEGER DEFAULT 0,
                    serial TEXT, usb_path TEXT, PRIMARY KEY(session,request))""")
                conn.execute("""CREATE TABLE IF NOT EXISTS lc001_readbacks (
                    session TEXT, request TEXT, expected TEXT NOT NULL, observed TEXT, devnum INTEGER,
                    refusal TEXT, PRIMARY KEY(session,request))""")
            previous = conn.execute("SELECT binding FROM sessions WHERE id=?", (session_id,)).fetchone()
            if previous:
                if previous[0] != hil_digest(grant):
                    raise RuntimeError("session ID is already bound to another request")
                raise RuntimeError("session already exists; reconcile its original receipt")
            if (conn.execute("SELECT 1 FROM sqlite_master WHERE name='d04_fixture_inspection_v1'").fetchone()
                    and conn.execute("""SELECT 1 FROM d04_fixture_inspection_v1 i
                        LEFT JOIN sessions s ON s.id=i.session LEFT JOIN sessions r ON r.id=i.recovery
                        WHERE s.state IS NOT 'reconciled' OR r.state IS NOT 'closed'""").fetchone()):
                raise HilMachineBusy("Incomplete Water fixture restoration requires review")
            if fixture_custody is not None:
                if (not recovery_only or grant["request"]["windows_transaction_id"] != session_id
                        or grant.get("comparison_id") or reserve < 600):
                    raise HilMachineBusy("Invalid Water recovery owner")
                conn.execute("BEGIN IMMEDIATE")
                hil_fixture_inspection(conn, grant, boot, recovery_binding, fixture_custody)
            _require_rack_clear(conn)
            # A post-stop inspection is valid only for the original owner.
            # An interrupted or failed restore cannot inherit that clearance.
            if (conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' "
                             "AND name='hil_rack_inspection_v1'").fetchone()
                    and conn.execute("SELECT 1 FROM hil_rack_inspection_v1 i LEFT JOIN sessions s "
                                     "ON s.id=i.session WHERE s.state IS NOT 'closed' LIMIT 1").fetchone()):
                raise HilMachineBusy("Unfinished inspected rack session requires operator recovery")
            unsettled = conn.execute("SELECT id,recovery FROM sessions WHERE state NOT IN ('closed','reconciled')").fetchall()
            recovery = hil_digest(recovery_binding)
            if unsettled and (not recovery_only or any(row[1] != recovery for row in unsettled)):
                raise RuntimeError(f"prior HIL session requires reconciliation: {unsettled[0][0]}")
            expires = started + duration
            with conn:
                if grant.get("comparison_id"):
                    conn.execute("BEGIN IMMEDIATE")
                    conn.execute("CREATE TABLE IF NOT EXISTS comparison_legs(session TEXT PRIMARY KEY, campaign TEXT NOT NULL)")
                    if conn.execute("SELECT 1 FROM sessions JOIN comparison_legs ON sessions.id=comparison_legs.session "
                                    "WHERE campaign=? AND close_requested=1", (grant["comparison_id"],)).fetchone():
                        raise RuntimeError("Benchmark campaign was revoked")
                    conn.execute("INSERT INTO comparison_legs VALUES(?,?)", (session_id, grant["comparison_id"]))
                conn.execute("INSERT INTO sessions(id,binding,boot,expires,state,recovery,can_close) VALUES(?,?,?,?,?,?,?)",
                             (session_id, hil_digest(grant), boot, expires, "open", recovery, grant["restore_on_close"]))
            owner = cls(conn, session_id, boot, clock, expires, reserve)
            owner.recovery_only = recovery_only
            owner.previous_sessions = [row[0] for row in unsettled]
            owner.inhibited_grant = (hil_digest(grant) if {"inhibited_pair", "c01", "c02", "c03", "c04", "d12", "d03", "d04"} & grant.get("request", {}).keys()
                                     else None)
            owner.candidates = grant["candidates"]
            owner.max_attempts = grant["max_attempts"]
            owner.release = recovery_binding["release"]
            owner.lock_acquire_ms = (acquired - started) * 1000
            yield owner

    def dfu_permit(self, request_id, artifact, digest, *, strict, lc001_wired=False, motion_predecessor=None):
        token = secrets.token_hex(32)
        with self.conn:
            self.conn.execute("BEGIN IMMEDIATE")
            _require_rack_clear(self.conn)
            if self.inhibited_grant and request_id != "close":
                if not lc001_wired or not strict or request_id != "candidate-1" or digest != self.candidates[0][1]:
                    raise HilMachineBusy("Watchdog check requires the first wired candidate")
                token = "wdg1." + token
                self.conn.execute("""CREATE TABLE IF NOT EXISTS lc001_watchdog_v1 (
                    session TEXT PRIMARY KEY, request TEXT NOT NULL, approval TEXT NOT NULL, evidence TEXT)""")
                self.conn.execute("INSERT INTO lc001_watchdog_v1(session,request,approval) VALUES(?,?,?)",
                                  (self.id, request_id, self.inhibited_grant))
            if lc001_wired:
                if not strict or self.conn.execute("SELECT 1 FROM lc001_readbacks WHERE session=? AND refusal IS NOT NULL",
                                                   (self.id,)).fetchone():
                    raise HilMachineBusy("LC-001 target identity is unverified; attended recovery required")
                # An admitted download can fail partway. The next transfer must prove its entire predecessor.
                last = self.conn.execute("SELECT p.sha FROM dfu_permits p JOIN lc001_readbacks r "
                                         "ON (p.session,p.request)=(r.session,r.request) WHERE p.session=? "
                                         "AND p.serial IS NOT NULL AND r.devnum IS NOT NULL ORDER BY p.rowid DESC LIMIT 1",
                                         (self.id,)).fetchone()
                expected = last[0] if last else self.release[1]
                if motion_predecessor is not None:
                    if (not self.recovery_only or request_id != "close" or digest != self.release[1]
                            or last or len(self.previous_sessions) != 1):
                        raise HilMachineBusy("Invalid release-only motion recovery")
                    previous, = self.previous_sessions
                    proof = self.conn.execute("""SELECT p.sha FROM dfu_permits p JOIN lc001_readbacks r
                        ON (r.session,r.request)=(p.session,p.request) WHERE p.session=? AND p.request='candidate-1'
                        AND p.used=1 AND p.serial IS NOT NULL AND r.expected=r.observed AND r.refusal IS NULL
                        AND NOT EXISTS(SELECT 1 FROM dfu_permits WHERE session=? AND request<>'candidate-1')""",
                        (previous, previous)).fetchall()
                    if proof != [(motion_predecessor,)]:
                        raise HilMachineBusy("Missing original candidate download proof")
                    expected = motion_predecessor
                self.conn.execute("INSERT INTO lc001_readbacks(session,request,expected) VALUES(?,?,?)",
                                  (self.id, request_id, expected))
            self.conn.execute("INSERT INTO dfu_permits(session,request,token,path,sha,strict) VALUES(?,?,?,?,?,?)",
                              (self.id, request_id, hil_digest(token), str(artifact), digest, strict))
        return token

    def execute(self, request_id, kind, binding, action, *, timeout_s):
        """A completed duplicate returns its receipt. An uncertain request never re-enters action."""
        if kind not in ("candidate", "restore"):
            raise ValueError("unknown HIL stage")
        digest = hil_digest(binding)
        row = self.conn.execute("SELECT kind,binding,state,receipt FROM requests WHERE session=? AND id=?",
                                (self.id, request_id)).fetchone()
        if row:
            if row[:2] != (kind, digest):
                raise RuntimeError("request ID already bound to different firmware or action")
            if row[2] != "complete":
                raise RuntimeError("uncertain flash; inspect the original request")
            return json.loads(row[3])
        state, must_close = self.conn.execute("SELECT state,close_requested FROM sessions WHERE id=?", (self.id,)).fetchone()
        if state != "open":
            raise RuntimeError("session no longer admits new requests")
        if kind == "candidate":
            if must_close:
                raise RuntimeError("session close requested")
            if self.recovery_only:
                raise RuntimeError("recovery-only session cannot dispatch a candidate")
            attempts, = self.conn.execute("SELECT COUNT(*) FROM requests WHERE session=? AND kind='candidate'",
                                          (self.id,)).fetchone()
            if binding not in self.candidates or attempts >= self.max_attempts:
                raise RuntimeError("candidate or attempt count outside session grant")
            if not 0 < timeout_s <= self.expires - self.reserve - self.clock():
                raise RuntimeError("session expired or recovery time is reserved")
            if self.conn.execute("SELECT 1 FROM requests WHERE session=? AND state='started'",
                                 (self.id,)).fetchone():
                raise RuntimeError("prior flash is unresolved")
        elif binding != self.release:
            raise RuntimeError("restore does not match the pinned release")
        elif not 0 < timeout_s <= self.expires - self.clock():
            raise RuntimeError("insufficient authorization time for verified recovery")
        with self.conn:
            # Serialize the final admission check with a concurrently requested close.
            self.conn.execute("BEGIN IMMEDIATE")
            _require_rack_clear(self.conn)
            if kind == "candidate" and self.closing():
                raise RuntimeError("session close requested or recovery time is reserved")
            self.conn.execute("INSERT INTO requests VALUES(?,?,?,?,?,NULL,?,NULL)",
                              (self.id, request_id, kind, digest, "started", self.clock()))
            if kind == "restore":
                self.conn.execute("UPDATE sessions SET state='closing' WHERE id=?", (self.id,))
        result = action()
        with self.conn:
            self.conn.execute("UPDATE requests SET state='complete',receipt=?,completed=? WHERE session=? AND id=?",
                              (json.dumps(result, allow_nan=False), self.clock(), self.id, request_id))
        return result

    def finish(self, report, *, verified):
        # Even a successfully restored failed candidate keeps its original failed verdict.
        with self.conn:
            if verified:
                self.conn.execute("BEGIN IMMEDIATE")
                _require_rack_clear(self.conn)
            self.conn.execute("UPDATE sessions SET state=?,report=? WHERE id=?",
                              ("closed" if verified else "recovery-required", json.dumps(report), self.id))
            if verified and self.recovery_only and report.get("final_firmware_role") == "released" and report.get("status") == "passed":
                for previous in self.previous_sessions:
                    self.conn.execute("UPDATE sessions SET state='reconciled' WHERE id=?", (previous,))

    def closing(self):
        flag, = self.conn.execute("SELECT close_requested FROM sessions WHERE id=?", (self.id,)).fetchone()
        return bool(flag or self.clock() >= self.expires - self.reserve)

    def serve(self, receive, dispatch, close):
        """Let a Pi owner wait for requests through idle edits and close independently of the client.

        receive(seconds) must return by its deadline, using HIL_IDLE for an idle
        interval and None for end of input.
        The close callback owns verified released restoration and final publication.
        """
        try:
            while not self.closing():
                # Check a durable close signal even when the client has disappeared.
                request = receive(min(1.0, max(0.0, self.expires - self.reserve - self.clock())))
                if request is None or self.closing():
                    break
                if request is not HIL_IDLE:
                    dispatch(request)
        finally:
            close()
