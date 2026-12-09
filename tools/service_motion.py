"""LC-001 Production 2019 operator confirmations and offline report checks."""
from contextlib import closing
import json
import hashlib
import math
import os
from pathlib import Path
import secrets
import select
import sqlite3
import sys
import time
from uuid import UUID

if __package__:
    from . import hil_pilot_contract as contract, pi_hil_session as hil
    from .pressure_cadence_report import validate_attended_handshake
else:
    import hil_pilot_contract as contract
    import pi_hil_session as hil
    from pressure_cadence_report import validate_attended_handshake


PROMPTS = {
    "socket6-diag-fixture": "Confirm the other axes are inhibited, Z supported and the uncoupled motor secured. Keep hands and tools clear of the shaft throughout. Switch motor power ON. Watch one full control run and one shorter automatic stop at the same speed.",
    "socket6-sweep-fixture": "Verify other axes are inhibited and the unloaded motor is secured with its shaft clear. Switch motor power ON. Watch three two-second runs in one direction at increasing speeds. Keep clear; do not apply a load.",
    "socket6-fixture": "Verify the other axes are inhibited, the unloaded motor is secured and the shaft is clear. Switch socket 6 motor power ON, stay clear and watch the shaft turn out and return.",
    "socket6-recovery": "Switch motor power OFF. Verify the shaft is stationary, motor power is isolated and the Pi and Octopus logic remain on for release restoration. If Y is on J13, keep motor power OFF until restoration is verified and Y is returned to J4 with all board power isolated.",
    "print-fixture": "Verify the familiar head, fluid and plate, calibrated rack and plate positions, clear travel and safe venting. Keep motor power inhibited until the app opens. Enable it yourself when ready to home.",
    "print-recovery": "Verify the app has closed, the head is unloaded, pressure is vented to ambient, axes are stationary, Z is safe, motor power is inhibited and reset is safe.",
    "fixture": "Verify the empty gripper, head-free, plate-free full XYZ travel and that Z is safe if holding torque drops anywhere. Enable motor power only when clear.",
    "long-z": "Verify Z is up and the entire Z travel at X=43000, Y=13000 is clear to 80000 steps.",
    "recovery": "Physically verify all axes are stationary, Z is supported, motor power is inhibited and reset is safe.",
}


Y_TRIALS = ("free-space control", "cushioned contact")
Y_READY = ("socket6-y-fixture", "cushion-ready")
Y_OBSERVE = ("control-observe", "cushion-observe")
PROMPTS[Y_READY[0]] = (
    "Motor power OFF, logic ON. Y on J13, J4 empty, J29 connected. Exercise J29 for one second, "
    "then release for one second. No sled. At the original mark confirm 47–53 mm of free travel "
    "away from home to the relaxed cushion. Mark the start and measure maximum outward travel. "
    "Other axes inhibited, Z supported. Hands clear, cutoff in reach. Power ON, Y for the 10 mm control.")
PROMPTS[Y_OBSERVE[0]] = (
    "Motor power OFF, logic ON. Y only if motion was smooth, away from home, and the maximum "
    "outward excursion including coast and measurement uncertainty was within 9.5–10.5 mm. "
    "S = lost motion, F = failed start, N = outside bounds or uncertain. Only Y admits contact setup.")
PROMPTS[Y_READY[1]] = (
    "Motor power OFF. Manually set and mark an 8–9 mm gap to the relaxed cushion. Verify that range "
    "including measurement uncertainty, at least 5 mm from first touch to rigid contact, and at "
    "least 13 mm from the carriage to rigid contact. Stop must be secure and square. Remove gauge, "
    "hands and tools. Cut power on loss of travel, stop displacement or unexpected motion. "
    "Power ON, Y for one identical outward move; N if you cannot verify the setup.")
PROMPTS[Y_OBSERVE[1]] = (
    "Motor power OFF, logic ON. Y = observed compression with continued travel, M = missed cushion, "
    "S = observed contact then loss of travel, F = failed to start, N = uncertain or other stop.")


def cushion_envelope(trial):
    """Fixture limits in mm, conditional on the operator checking the control excursion and gap."""
    gap_min, gap_max = {Y_TRIALS[0]: (47, 53), Y_TRIALS[1]: (8, 9)}[trial]
    # The operator checks the entire free excursion, including coast. Reserve a further
    # 0.5 mm for trial-to-trial variation before comparing with the rigid backing.
    excursion_max = 10.5 + 0.5
    return dict(gap_min_mm=gap_min, gap_max_mm=gap_max, outward_bound_mm=excursion_max,
                compression_bound_mm=max(0, excursion_max - gap_min),
                rigid_clearance_min_mm=gap_min + 5 - excursion_max)


def open_gate(db, session, run, stage, max_seconds):
    now = hil.hil_clock()
    with db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("""CREATE TABLE IF NOT EXISTS motion_2019_gates(
            session TEXT, stage TEXT, run INTEGER, nonce TEXT, opened REAL, deadline REAL,
            answer TEXT, answered REAL, PRIMARY KEY(session,stage))""")
        state, close, boot, expiry = db.execute(
            "SELECT state,close_requested,boot,expires FROM sessions WHERE id=?", (session,)).fetchone()
        recovery = stage in ("recovery", "print-recovery", "socket6-recovery")
        deadline = min(now + max_seconds, expiry - (340 if recovery else 600))
        if (stage not in PROMPTS or boot != hil.hil_boot_id() or now >= deadline
                or state != ("closing" if recovery else "open") or (close and not recovery)):
            raise ValueError(f"Cannot open {stage} confirmation")
        db.execute("INSERT INTO motion_2019_gates VALUES(?,?,?,?,?,?,NULL,NULL)",
                   (session, stage, run, secrets.token_hex(8), now, deadline))


def gate_status(db, session, stage):
    row = db.execute("""SELECT g.answer,g.deadline,s.state,s.close_requested,s.boot
        FROM motion_2019_gates g JOIN sessions s ON s.id=g.session
        WHERE g.session=? AND g.stage=?""", (session, stage)).fetchone()
    recovery = stage in ("recovery", "print-recovery", "socket6-recovery")
    if (not row or hil.hil_clock() >= row[1] or row[4] != hil.hil_boot_id()
            or row[2] != ("closing" if recovery else "open")
            or (row[3] and not recovery)):
        return "expired"
    return row[0] or "pending"


def answer_gate(db, session, run, stage, nonce, affirmative):
    answer = "confirmed" if affirmative is True else "denied" if affirmative is False else affirmative
    valid = {"confirmed", "denied"}
    if stage in Y_OBSERVE:
        valid.update(("stalled", "failed_start"))
    if stage == Y_OBSERVE[1]:
        valid.add("missed")
    if answer not in valid:
        raise ValueError("Invalid operator answer")
    with db:
        db.execute("BEGIN IMMEDIATE")
        if gate_status(db, session, stage) != "pending":
            raise ValueError("Confirmation expired or already answered")
        changed = db.execute("""UPDATE motion_2019_gates SET answer=?,answered=?
            WHERE session=? AND stage=? AND run=? AND nonce=? AND answer IS NULL""",
            (answer, hil.hil_clock(), session, stage, run, nonce))
        if changed.rowcount != 1:
            raise ValueError("Confirmation identity changed")


def wait_for_operator(db, session, run, stage):
    open_gate(db, session, run, stage, 120)
    while (status := gate_status(db, session, stage)) == "pending":
        time.sleep(0.1)
    if stage in Y_OBSERVE and status in ("confirmed", "stalled", "failed_start", "denied", "missed"):
        return dict(gate_receipt(db, session, stage, expected=status),
                    observation={"confirmed": "smooth" if stage == Y_OBSERVE[0] else "contact_with_travel",
                                 "missed": "no_contact", "stalled": "loss_of_motion", "failed_start": "failed_to_start", "denied": "uncertain_stop"}[status])
    if status != "confirmed":
        raise ValueError(f"Operator {stage} confirmation {status}")
    return gate_receipt(db, session, stage)


def gate_receipt(db, session, stage, *, expected="confirmed"):
    run, nonce, opened, deadline, answer, answered = db.execute(
        "SELECT run,nonce,opened,deadline,answer,answered FROM motion_2019_gates WHERE session=? AND stage=?",
        (session, stage)).fetchone()
    if answer != expected or not opened <= answered < deadline:
        raise ValueError(f"Missing live {stage} confirmation")
    return dict(stage=stage, session=session, run_id=run, nonce=nonce, opened=opened,
                deadline=deadline, answered=answered)


def validates_receipt(gate, stage, session, run):
    times = [gate[key] for key in ("opened", "answered", "deadline")]
    return (all(type(t) in (int, float) and math.isfinite(t) for t in times)
            and times[0] <= times[1] < times[2] <= times[0] + (60 if stage == "long-z" else 120)
            and (gate["stage"], gate["session"], gate["run_id"]) == (stage, session, run)
            and isinstance(gate["nonce"], str) and len(gate["nonce"]) == 16
            and all(c in "0123456789abcdef" for c in gate["nonce"]))


def report_digest(raw):
    return hashlib.sha256(json.dumps(raw, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def operator_console(session):
    if str(UUID(session)) != session or not sys.stdin.isatty():
        raise ValueError("Use an attended terminal and the exact session UUID")
    import termios  # The interactive console runs on the Pi.

    fd = sys.stdin.fileno()
    uri = (hil.hil_control_root() / "sessions.sqlite").as_uri() + "?mode=rw"
    with closing(sqlite3.connect(uri, uri=True, timeout=1)) as db:
        seen = set()
        stop = hil.hil_clock() + 2700
        while hil.hil_clock() < stop:
            session_row = db.execute("SELECT state,expires FROM sessions WHERE id=?", (session,)).fetchone()
            if session_row and (session_row[0] not in ("open", "closing") or hil.hil_clock() >= session_row[1]):
                return
            if db.execute("SELECT 1 FROM sqlite_master WHERE name='motion_2019_gates'").fetchone():
                for stage, run, nonce in db.execute("SELECT stage,run,nonce FROM motion_2019_gates WHERE session=?",
                                                    (session,)).fetchall():
                    if stage in seen or gate_status(db, session, stage) != "pending":
                        continue
                    seen.add(stage)
                    # Discard type-ahead, including an unfinished line from the preceding prompt.
                    termios.tcflush(fd, termios.TCIFLUSH)
                    choices = "Y/M/F/S/N" if stage == Y_OBSERVE[1] else "Y/F/S/N" if stage == Y_OBSERVE[0] else "Y/N"
                    print(f"{PROMPTS[stage]}\nEnter {choices} and press Enter.", flush=True)
                    try:
                        while gate_status(db, session, stage) == "pending":
                            if not select.select([fd], [], [], 0.2)[0]:
                                continue
                            # Read from the terminal directly so Python cannot buffer a later reply.
                            line = os.read(fd, 4096)
                            if not line:
                                return  # Terminal detached. The Pi owns the pending gate and deadline.
                            reply = line.strip().lower()
                            affirmative = reply in (b"y", b"yes")
                            observed = {b"s": "stalled", b"f": "failed_start"}.get(reply) if stage in Y_OBSERVE else None
                            if stage == Y_OBSERVE[1] and reply == b"m":
                                observed = "missed"
                            if not line.endswith(b"\n") or not (observed or affirmative or reply in (b"n", b"no", b"abort")):
                                print(f"Please enter {choices}.", flush=True)
                                continue
                            answer_gate(db, session, run, stage, nonce, observed or affirmative)
                            print("Recorded." if stage in Y_OBSERVE else "Confirmed." if affirmative else "Declined.", flush=True)
                            break
                    except ValueError as exc:
                        print(exc, flush=True)
                    if stage in ("recovery", "print-recovery", "socket6-recovery"):
                        return
            time.sleep(0.2)


def analyze(raw):
    validate_attended_handshake(raw)
    rows = raw["results"]
    ids = [r["test_id"] for r in rows]
    if (ids != [1006, 1041, 2012, 2013, 2015, 2016] or raw["profile"] != "FULL"
            or raw["aborted"] is not False or raw.get("reset_report") or raw.get("startup_reset_report")
            or raw["summary"] != dict(total=6, passed=6, failed=0) or not all(r["pass"] is True for r in rows)
            or rows[0]["metrics"].get("service_2019") != 1):
        raise ValueError("Incomplete Production motion suite or wrong image")
    stopped = [row for row in raw["host_checks"] if row["name"] == "service_motion_stopped"]
    if len(stopped) != 1 or stopped[0]["details"] != {"run_id": raw["run_id"]} or stopped[0]["pass"] is not True:
        raise ValueError("Missing MCU standstill witness")
    clearance, = raw["operator_interactions"]
    if (not validates_receipt(clearance, "long-z", clearance["session"], raw["run_id"])
            or clearance["prior_ids"] != ids[:4] or clearance["mcu_confirmed"] is not True
            or str(UUID(clearance["session"])) != clearance["session"] or not clearance["nonce"]):
        raise ValueError("Missing live long-Z clearance before the Z leg")
    manifest = Path(__file__).parent / "qualification/manifests/motion_envelope_service_v1.json"
    rules = json.loads(manifest.read_bytes())["analysis_rules"]
    for row in rows[2:]:
        for key, rule in rules[str(row["test_id"])]["metrics"].items():
            value = row["metrics"].get(key)
            if (type(value) is not int or value < 0 or value > rule.get("max", value)
                    or value != rule.get("equals", value)):
                raise ValueError(f"Failed motion metric {row['test_id']} {key}")
    stamp = rows[0]["metrics"]["build_epoch"]
    return dict(run_id=raw["run_id"], session=clearance["session"], clearance=clearance,
                boot=contract.safe_boot_count(raw), build_stamp=contract.pilot_live_stamp(raw, stamp))


if __name__ == "__main__":
    operator_console(sys.argv[1])
