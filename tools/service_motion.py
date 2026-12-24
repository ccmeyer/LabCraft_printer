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
    "regulator-clear": "Retained print limit during regulation. Keep motor power inhibited. Confirm Clear Queue only. This discards pending work and cannot resume printing.",
    "regulator-home": "Clear confirmed. Verify both syringes free to home and vent, sensors connected, switches released, outlets head-free at ambient, gripper empty and workspace clear. With E-stop in reach, enable both drives and confirm Rehome Regulators once. Keep clear through restoration.",
    "print-fixture": "For Water96, verify the Water head in slot 1, empty gripper, shallow 384-well plate, calibrated rack and plate positions, clear travel and safe venting. Keep motor power inhibited until the app opens. Enable it yourself when ready to home.",
    "pickup-fixture": "Verify Water in slot 1, empty gripper, shallow 384-well plate, calibrated positions, safe venting and clear travel for Home and rack transfer. With the E-stop in reach, enable motor power when ready. On confirmation the app connects, enables motors and Homes automatically. Observe the Y switch and backoff. No dispensing.",
    "calibration-fixture": "Verify 200 uL Water in slot 1, empty gripper, shallow 384-well plate, calibrated positions, imager ready to receive droplets, safe venting and clear travel through return and park. With the E-stop in reach, enable motor power when ready. Confirmation starts automatic Home. Observe Y travel, switch and backoff. Stop on any anomaly. Imager calibration only, no array.",
    "array-fixture": "Verify 200 uL Water in slot 1, empty gripper, imager ready, empty shallow 384-well plate seated for columns 1 to 6, calibrated positions, safe venting and clear travel through return and park. With the E-stop in reach, enable motor power when ready. Confirmation starts automatic Home. Observe Y travel, switch and backoff. Stop on any anomaly. After pickup confirmation the app calibrates and prints one 96-well array with one Pause and Resume.",
    "print-recovery": "Verify the app has closed, the head is unloaded, pressure is vented to ambient, axes are stationary, Z is safe, motor power is inhibited and reset is safe.",
    "fixture": "Verify the empty gripper, head-free, plate-free full XYZ travel and that Z is safe if holding torque drops anywhere. Enable motor power only when clear.",
    "long-z": "Verify Z is up and the entire Z travel at X=43000, Y=13000 is clear to 80000 steps.",
    "recovery": "Physically verify all axes are stationary, Z is supported, motor power is inhibited and reset is safe.",
}


def open_gate(db, session, run, stage, max_seconds):
    now = hil.hil_clock()
    with db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("""CREATE TABLE IF NOT EXISTS motion_2019_gates(
            session TEXT, stage TEXT, run INTEGER, nonce TEXT, opened REAL, deadline REAL,
            answer TEXT, answered REAL, PRIMARY KEY(session,stage))""")
        state, close, boot, expiry = db.execute(
            "SELECT state,close_requested,boot,expires FROM sessions WHERE id=?", (session,)).fetchone()
        recovery = stage in ("recovery", "print-recovery")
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
    recovery = stage in ("recovery", "print-recovery")
    if (not row or hil.hil_clock() >= row[1] or row[4] != hil.hil_boot_id()
            or row[2] != ("closing" if recovery else "open")
            or (row[3] and not recovery)):
        return "expired"
    return row[0] or "pending"


def answer_gate(db, session, run, stage, nonce, affirmative):
    with db:
        db.execute("BEGIN IMMEDIATE")
        if gate_status(db, session, stage) != "pending":
            raise ValueError("Confirmation expired or already answered")
        changed = db.execute("""UPDATE motion_2019_gates SET answer=?,answered=?
            WHERE session=? AND stage=? AND run=? AND nonce=? AND answer IS NULL""",
            ("confirmed" if affirmative else "denied", hil.hil_clock(), session, stage, run, nonce))
        if changed.rowcount != 1:
            raise ValueError("Confirmation identity changed")


def wait_for_operator(db, session, run, stage):
    open_gate(db, session, run, stage, 120)
    while (status := gate_status(db, session, stage)) == "pending":
        time.sleep(0.1)
    if status != "confirmed":
        raise ValueError(f"Operator {stage} confirmation {status}")
    return gate_receipt(db, session, stage)


def gate_receipt(db, session, stage):
    run, nonce, opened, deadline, answer, answered = db.execute(
        "SELECT run,nonce,opened,deadline,answer,answered FROM motion_2019_gates WHERE session=? AND stage=?",
        (session, stage)).fetchone()
    if answer != "confirmed" or not opened <= answered < deadline:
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
                    print(f"{PROMPTS[stage]}\nType Y to confirm or N to decline, then press Enter.", flush=True)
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
                            if not line.endswith(b"\n") or not (affirmative or reply in (b"n", b"no", b"abort")):
                                print("Please enter Y or N.", flush=True)
                                continue
                            answer_gate(db, session, run, stage, nonce, affirmative)
                            print("Confirmed." if affirmative else "Declined.", flush=True)
                            break
                    except ValueError as exc:
                        print(exc, flush=True)
                    if stage in ("recovery", "print-recovery"):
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
