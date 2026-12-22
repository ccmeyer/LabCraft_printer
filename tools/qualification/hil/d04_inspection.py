"""Owner-only D04 inspection rehearsal. No new owner, hardware grant or manual unlock."""

import json
import os
import secrets

from . import batch, inhibited
from .batch import digest, locked, require


# Every statement must be answered after quiescence. In particular, an
# application decision that it is safe to Home a held head is insufficient.
CONDITIONS = ("stopped", "drives_inhibited", "head_back_in_slot_1", "gripper_empty",
              "clear_of_rack", "pressure_ambient", "reset_and_vent_safe")


def _check(owner, binding, result, state):
    db = owner.conn
    session = owner.id
    row = db.execute("""SELECT s.binding,s.boot,s.state,s.close_requested,s.expires,h.contact,
                        w.state,w.binding,w.parent,w.worker,w.receipt,r.binding,r.clearance
                        FROM sessions s JOIN inhibited_contact_v1 h ON h.session=s.id
                        JOIN inhibited_work_v1 w ON w.session=s.id
                        JOIN hil_rack_hold_v1 r ON r.session=s.id WHERE s.id=?""", (session,)).fetchall()
    now = owner.clock()
    require(len(row) == 1 and row[0][:5] == (binding["approval"], owner.boot, "open", 0, owner.expires)
            and owner.boot == binding["pi_boot"] == "mock-host" == inhibited.hil.hil_boot_id()
            and not owner.recovery_only
            and owner.release == batch.RELEASE and owner.expires - now >= batch.RESTORE
            and row[0][5] is not None and 0 <= now - row[0][5] < 3,
            "Lost inspection contact, time or ownership")
    (_, _, _, _, _, _, work, raw, parent, worker, receipt, hold, clearance), = row
    require(work == state and parent == worker == os.getpid() and receipt is None
            and hold == digest(binding) == digest(json.loads(raw)) and clearance is None
            and binding["operator"] == "simulated" and binding["claim"]["session"] == session
            and result["stop"] and result["status"] == "failed" and result["admitted"] is False
            and result["clearance"] == "unconfirmed" and "service" not in result,
            "D04 interruption is not eligible for inspection")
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
    frozen = digest(result)
    identity = digest(binding)
    with locked(db):
        link.require_quiescent()
        start = _check(owner, binding, result, "claimed")
        prompt = dict(session=owner.id, binding=identity, failure=frozen, machine=binding["machine_uuid"],
                      store=binding["store"], boot=owner.boot, release=list(owner.release),
                      operator=binding["operator"], nonce=secrets.token_hex(16),
                      checks=list(CONDITIONS), issued=start, expires=owner.expires - batch.RESTORE)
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
    require(type(answer) is dict and digest(answer) == digest(expected), "D04 inspection not confirmed")
    with locked(db):
        link.require_quiescent()
        now = _check(owner, binding, result, "interrupted")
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
