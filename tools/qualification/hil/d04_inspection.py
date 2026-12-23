"""Owner-only D04 inspection rehearsal. No new owner, hardware grant or manual unlock."""

from dataclasses import dataclass
import json
import os
import secrets

from . import batch, inhibited
from .batch import digest, locked, require


# Every statement must be answered after quiescence. In particular, an
# application decision that it is safe to Home a held head is insufficient.
CONDITIONS = ("stopped", "drives_inhibited", "head_back_in_slot_1", "gripper_empty",
              "clear_of_rack", "pressure_ambient", "reset_and_vent_safe")


def _decisions(db, session):
    return db.execute("""SELECT stage,prompt,decision FROM d04_confirmation_v1
        WHERE session=? ORDER BY rowid""", (session,)).fetchall()


def stopped(worker, link, prompt):
    """Retire one claim after a deliberate refusal, never after lost contact or a crash."""
    permit = worker.permit
    db = permit.db
    link.require_quiescent()
    require(worker.confirmations and worker.confirmations.busy and worker.writes
            and worker.adapter is link.capture and link.board._worker is worker
            and prompt["stage"] in ("open", "loaded", "withdrawn")
            and worker.adapter.collector.failure == "D04 operator confirmation refused",
            "Missing controlled D04 stop")
    with locked(db):
        worker.check()
        rows = _decisions(db, permit.session)
        require(rows[-1] == (prompt["stage"], json.dumps(prompt, sort_keys=True), None)
                and prompt["authority"] == worker.confirmations.authority and permit.key[2] != permit.key[3],
                "Wrong D04 stop request")
        record = dict(session=permit.session, binding=worker.binding_digest, parent=os.getppid(),
                      worker=os.getpid(), question=digest(prompt), decisions=digest(rows),
                      writes=worker.writes, failure=worker.adapter.collector.failure)
        db.execute("""CREATE TABLE IF NOT EXISTS d04_stop_v1 (
            session TEXT PRIMARY KEY, record TEXT NOT NULL)""")
        db.execute("INSERT INTO d04_stop_v1 VALUES(?,?)", (permit.session, json.dumps(record, sort_keys=True)))
        updated = db.execute("""UPDATE inhibited_work_v1 SET state='stopped'
            WHERE session=? AND token=? AND parent=? AND worker=? AND state='claimed' AND receipt IS NULL""",
            permit.key)
        require(updated.rowcount == 1, "D04 worker already retired")
    return digest(record)


@dataclass(frozen=True)
class StoppedWorker:
    """A private pipe receipt plus independent parent checks, never an exit code alone."""

    owner: object
    process: object
    pipe: object
    fingerprint: str
    question: str
    decisions: str
    reviewer: str
    port_idle: object

    def require_quiescent(self):
        db, session = self.owner.conn, self.owner.id
        require(self.pipe.closed and self.process.exitcode == 0 and not self.process.is_alive()
                and self.port_idle() is True, "D04 worker or port still active")
        row = db.execute("""SELECT s.record,w.binding,w.worker FROM d04_stop_v1 s
            JOIN inhibited_work_v1 w ON w.session=s.session WHERE s.session=?""", (session,)).fetchone()
        transfers = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='d04_transfer_v1'")
        require(row and row[2] == self.process.pid and (not transfers.fetchone() or not db.execute(
                "SELECT 1 FROM d04_transfer_v1 WHERE session=?", (session,)).fetchone()), "Unverified D04 stop")
        record = json.loads(row[0])
        rows = _decisions(db, session)
        require(digest(record) == self.fingerprint and record["question"] == self.question
                and record["parent"] == os.getpid() and record["worker"] == self.process.pid
                and record["session"] == session and record["binding"] == digest(json.loads(row[1]))
                and record["decisions"] == digest(rows) == self.decisions and rows[-1][2] is None
                and digest(json.loads(rows[-1][1])) == self.question
                and json.loads(rows[-1][1])["reviewer"] == self.reviewer, "Changed D04 stop record")


def _check(owner, binding, result, state, worker_pid):
    db = owner.conn
    session = owner.id
    row = db.execute("""SELECT s.binding,s.boot,s.state,s.close_requested,s.expires,h.contact,
                        w.state,w.binding,w.parent,w.worker,w.receipt,r.binding,r.clearance
                        FROM sessions s JOIN inhibited_contact_v1 h ON h.session=s.id
                        JOIN inhibited_work_v1 w ON w.session=s.id
                        JOIN hil_rack_hold_v1 r ON r.session=s.id WHERE s.id=?""", (session,)).fetchall()
    now = owner.clock()
    require(len(row) == 1 and row[0][:5] == (binding["approval"], owner.boot, "open", 0, owner.expires)
            and owner.boot == binding["pi_boot"] == inhibited.hil.hil_boot_id()
            and not owner.recovery_only and owner.expires - now >= batch.RESTORE
            and row[0][5] is not None and 0 <= now - row[0][5] < 3,
            "Lost inspection contact, time or ownership")
    (_, _, _, _, _, _, work, raw, parent, worker, receipt, hold, clearance), = row
    require(work == state and parent == os.getpid() and worker == worker_pid and receipt is None
            and hold == digest(binding) == digest(json.loads(raw)) and clearance is None
            and binding["claim"]["session"] == session
            and result["stop"] and result["status"] == "failed" and result["admitted"] is False
            and result["clearance"] == "unconfirmed" and "service" not in result,
            "D04 interruption is not eligible for inspection")
    if binding["operator"] != "simulated":
        from . import d04_monitored
        require(binding["suite"] == d04_monitored.SUITE and worker != parent
                and owner.inhibited_grant == binding["approval"], "Wrong monitored inspection")
        d04_monitored.check_release(owner, binding["plan"])
        d04_monitored.check_candidate(owner, binding)
        return now
    require(owner.boot == "mock-host" and owner.release == batch.RELEASE, "Wrong simulation boot or release")
    requests = db.execute("SELECT id,kind,binding,state,receipt FROM requests WHERE session=?",
                          (session,)).fetchall()
    require(len(requests) == 1 and requests[0][:4] == (
                "candidate-1", "candidate", digest(owner.candidates[0]), "complete")
            and digest(json.loads(requests[0][4])) == digest(dict(boot=result["boot"], entry=result["entry"]))
            and not db.execute("SELECT 1 FROM dfu_permits").fetchone(),
            "Installation or simulated recovery scope changed")
    return now


def inspect(owner, binding, result, link, confirm):
    """Suspend a failed service before asking. Keep the owner lock but no SQL lock while waiting."""
    db = owner.conn
    supervised = isinstance(link, StoppedWorker)
    if supervised:
        require(link.owner is owner and link.process.pid != os.getpid(), "Wrong D04 inspection owner")
    worker_pid = link.process.pid if supervised else os.getpid()
    frozen = digest(result)
    identity = digest(binding)
    with locked(db):
        link.require_quiescent()
        start = _check(owner, binding, result, "stopped" if supervised else "claimed", worker_pid)
        prompt = dict(session=owner.id, binding=identity, failure=frozen, machine=binding["machine_uuid"],
                      store=binding["store"], boot=owner.boot, release=list(owner.release),
                      operator=binding["operator"], nonce=secrets.token_hex(16),
                      checks=list(CONDITIONS), issued=start, expires=owner.expires - batch.RESTORE)
        if supervised:
            prompt.update(reviewer=link.reviewer, worker=worker_pid, stop_record=link.fingerprint)
        db.execute("""CREATE TABLE IF NOT EXISTS hil_rack_inspection_v1 (
            session TEXT PRIMARY KEY, prompt TEXT NOT NULL, decision TEXT)""")
        db.execute("INSERT INTO hil_rack_inspection_v1(session,prompt) VALUES(?,?)",
                   (owner.id, json.dumps(prompt, sort_keys=True)))
        db.execute("UPDATE inhibited_work_v1 SET state='interrupted' WHERE session=?", (owner.id,))

    # Only a fresh response to this exact post-stop challenge can allow a
    # release-only close. Do not infer an answer from rack or queue state.
    answer = confirm(json.loads(json.dumps(prompt)))
    expected = dict(challenge=digest(prompt), operator=prompt["operator"],
                    checks=dict.fromkeys(CONDITIONS, True))
    if supervised:
        expected["reviewer"] = link.reviewer
    require(type(answer) is dict and digest(answer) == digest(expected), "D04 inspection not confirmed")
    with locked(db):
        link.require_quiescent()
        now = _check(owner, binding, result, "interrupted", worker_pid)
        require(now >= start and digest(result) == frozen and digest(binding) == identity,
                "Stale inspection or changed D04 evidence")
        decision = dict(prompt=prompt, answer=expected, confirmed=now)
        saved = db.execute("""UPDATE hil_rack_inspection_v1 SET decision=?
            WHERE session=? AND prompt=? AND decision IS NULL""",
            (json.dumps(decision, sort_keys=True), owner.id, json.dumps(prompt, sort_keys=True)))
        require(saved.rowcount == 1, "Spent or changed D04 inspection")
        updated = db.execute("""UPDATE hil_rack_hold_v1 SET clearance=?
            WHERE session=? AND binding=? AND clearance IS NULL""", (digest(decision), owner.id, identity))
        require(updated.rowcount == 1, "Missing original D04 hold")
        db.execute("UPDATE sessions SET close_requested=1 WHERE id=?", (owner.id,))
    result["inspection"] = decision
    return True
