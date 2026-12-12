"""LC-001 motion operator confirmations and offline report checks."""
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
    from . import y_threshold_search as y_search
    from . import hil_pilot_contract as contract, pi_hil_session as hil
    from .pressure_cadence_report import validate_attended_handshake
else:
    import y_threshold_search as y_search
    import hil_pilot_contract as contract
    import pi_hil_session as hil
    from pressure_cadence_report import validate_attended_handshake


PROMPTS = {
    "driver1-native-x-power": "Check four isolated address-0 sockets, X on J8C/J9C 7-8, no X PDN jump wires, PF2 for P/R. Both X motors connected, gantry square and centered, both switches clear, at least 50 mm free each way. Z independently supported, pressure ambient, gripper empty, heads and plate removed. Stay at the cutoff. Turn motor power ON for native readback and one short X move.",
    "driver1-z-power": "Verify Z is independently supported against a drop, the support allows both short free moves, Z home is clear, heads and plate are removed, other axes are stationary, gripper empty and pressure ambient. Keep clear with independent cutoff and E-stop in reach. Enable motor power for DRIVER0 readback, 800 units out and back, then one sensitive 800-unit move with a 50-unit reverse queued. Cut power if motion is unexpected.",
    "driver1-x-search-power": "Both X drives connected, gantry square, both switches clear, Z supported, gripper empty, heads and plate removed, pressure ambient. Confirm clear XY paths through (8000,8000) and even frame contact on both X sides over the diagonal. Before enabling power, verify the raw X switch-to-frame distance falls within 5.8 to 6.2 mm including measurement uncertainty (928 to 992 active X edges). If uncertain, enter N. The frame must accept repeated square approaches with local limits of 2000 edges after the raw switch at 2000 X edges/s and 2500 at 7589 X edges/s (up to 1072 or 1572 commanded edges after earliest contact). Keep clear for the 3200-edge release and re-home. Stand at the cutoff. Turn motor power ON for up to 20 automatic trials within SGTHRS 1-48 starting at 24. Watch for the first frame contact.",
    "driver1-x-search-reference": "Did the gantry actually reach the home-side X frame squarely on this pull, without visible racking? A brief click before stopping is acceptable. Y confirms physical contact. N or uncertainty ends the search. Keep clear for automatic release and re-homing.",
    "driver1-x-right-power": "Both X motors connected, gantry square and centered, both switches clear, at least 50 mm free each way. Z supported, pressure ambient, gripper empty, no heads or plate. Verify the PF2 shared feed and X wiring. Stand clear at the cutoff. Turn motor power ON for driver readback and ONE short X move in free space.",
    "driver1-x-reset": "Turn motor power OFF. Once stationary, check the gantry is square and both switches are clear with full X/Y homing travel clear. Leave motor power OFF, Pi and logic ON. Press and release the Octopus RESET once. Confirm for the fresh SAFE check.",
    "driver1-x-left-power": "After reset and SAFE, verify clear X/Y homing paths, both switches clear and the gantry square. Stand clear at the cutoff. Turn motor power ON for driver checks, X/Y homing and ONE short positive diagonal away from home. Cut power on unexpected motion.",
    "driver1-search-power": "Confirm the same Y home-side frame used for the 708-edge contact reference (about 7 mm), both switches clear, full X/Y homing paths and the free-space paths through X/Y 8,000 edges clear. The frame must accept repeated home-side contact at 2,000 and 7,589 edges/s. Keep Z supported, heads and plate removed, pressure at ambient, and the independent cutoff and E-stop within reach. Stand clear and turn motor power ON for up to 20 automatic trials. The machine will release and re-home between contacts. Cut power for unexpected motion.",
    "driver1-frame-power": "Verify the LC-001 optical-to-frame gap matches the grant and the frame can take the load for up to 1,000 commanded Y edges past expected contact. Both axes must start clear of their switches, with clear homing and diagonal paths. With Z supported and the independent cutoff in reach, stand clear and switch motor power ON. Confirm to home X and Y and run ONE diagonal toward the Y home-side frame. Cut power on unexpected motion.",
    "socket6-diag-fixture": "Confirm the other axes are inhibited, Z supported and the uncoupled motor secured. Keep hands and tools clear of the shaft throughout. Switch motor power ON. Watch one full control run and one shorter automatic stop at the same speed.",
    "socket6-sweep-fixture": "Verify other axes are inhibited and the unloaded motor is secured with its shaft clear. Switch motor power ON. Watch three two-second runs in one direction at increasing speeds. Keep clear; do not apply a load.",
    "socket6-fixture": "Verify the other axes are inhibited, the unloaded motor is secured and the shaft is clear. Switch socket 6 motor power ON, stay clear and watch the shaft turn out and return.",
    "socket6-recovery": "Switch motor power OFF. Verify the shaft is stationary, motor power is isolated and the Pi and Octopus logic remain on for release restoration. If Y is on J13, keep motor power OFF until restoration is verified and Y is returned to J4 with all board power isolated.",
    "print-fixture": "Verify the familiar head, fluid and plate, calibrated rack and plate positions, clear travel and safe venting. Keep motor power inhibited until the app opens. Enable it yourself when ready to home.",
    "print-recovery": "Verify the app has closed, the head is unloaded, pressure is vented to ambient, axes are stationary, Z is safe, motor power is inhibited and reset is safe.",
    "six-pressure": "Verify BOTH sensors connected, both outlets vent freely with no heads, pressure at ambient, P/R home travel clear, Z independently supported and gantry clear. Switch motor power ON only when safe for regulator homes and ten open-air print/refuel pairs.",
    "six-recovery": "Switch motor power OFF. Verify both channels vented to ambient, axes stationary, Z supported, Pi and Octopus logic ON and reset safe. Keep motor power OFF after restoration.",
    "fixture": "Verify the empty gripper, head-free, plate-free full XYZ travel and that Z is safe if holding torque drops anywhere. Enable motor power only when clear.",
    "long-z": "Verify Z is up and the entire Z travel at X=43000, Y=13000 is clear to 80000 steps.",
    "recovery": "Physically verify all axes are stationary, Z is supported, motor power is inhibited and reset is safe.",
}


Y_FOAM_READY = "socket6-y-fixture"
Y_FREE_READY = "socket6-y-free-fixture"
Y_FREE_RETURN = "socket6-y-free-return"
PROMPTS[Y_FREE_READY] = (
    "Motor power OFF, logic ON. Center Y at a visible mark with at least 100 mm clear each way, including cables. "
    "Remove pad, sled, plate and heads. Y on J13, J4 empty. Press J29 for one second and release for one second. "
    "With other axes inhibited, Z supported, cutoff within reach and hands clear, switch power ON. "
    "Watch four cycles of short out/back then long out/back. Cut power for unexpected movement or a missed return.")
PROMPTS[Y_FREE_RETURN] = (
    "Switch motor power OFF. Did all four short and four long out-and-back pairs move smoothly in clear travel "
    "and return to the mark? Y only if confirmed; N for lost travel, contact or uncertainty.")
Y_CONTACT_READY = "socket6-y-contact-fixture"
Y_FOAM_OBSERVE = "foam-observe"
FOAM_FIXTURE_MM = dict(gap=10, relaxed_thickness=12, approximate_compressed_thickness=5,
                       commanded_travel=20)
FOAM_OBSERVATIONS = {"confirmed": "contact_with_travel", "missed": "no_contact",
                     "stalled": "observed_motor_stall", "carriage_stopped": "carriage_loss_only",
                     "failed_start": "failed_to_start", "denied": "uncertain_stop"}
PROMPTS[Y_FOAM_READY] = (
    "Motor power OFF, logic ON. Y on J13, J4 empty, J29 connected. Press the Y home switch for "
    "one second and release for one second. Secure the 12 mm dense foam against the far end. "
    "Set 10 mm from the carriage to the relaxed face and verify at least 22 mm to the rigid backing "
    "along the actual path. Remove the gauge. No sled, other axes inhibited, Z supported. "
    "Observe the carriage and marked motor pulley. Hands clear, cutoff in reach. "
    "Power ON, Y for ONE 20 mm outward command. Cut power for a shifting fixture or unexpected motion.")
PROMPTS[Y_CONTACT_READY] = (
    "Motor power OFF, logic ON. Y on J13, J4 empty, switch on J29. Press J29 for one second "
    "and release for one second. The carriage already touches the secured pad against the fixed frame "
    "stop away from home. Check the pad and stop can take the full motor load for this one-second "
    "command without shifting or damaging the machine. No hands holding the fixture, no sled, other "
    "axes inhibited, Z supported. Watch the marked pulley, keep the cutoff in reach, and cut power for "
    "unexpected movement or fixture slip. With hands clear, power ON and enter Y for one 2000-edge command.")
PROMPTS[Y_FOAM_OBSERVE] = (
    "Motor power OFF, logic ON. S = saw the marked pulley lose advance or visibly strain against "
    "the pad without advancing during the command. L = carriage stopped, pulley unconfirmed. "
    "Y = compression with continued travel, M = missed contact, F = failed to drive, N = uncertain.")


MARK_ANSWERS = {"y-mark-free": "free", "y-mark-contact": "pad"}
PROMPTS["y-mark-free"] = (
    "FREE-SPACE BLOCK (pulls 1-5). Motor power OFF. Place Y at the FREE mark with more than "
    "the full 30 mm plus coast clear away from home. Verify the pad is out of reach. "
    "Identify the mark you are actually using. Leave power OFF until the pull-ready prompt.")
PROMPTS["y-mark-contact"] = (
    "PADDED BLOCK (pulls 6-20). Motor power OFF. Change to the PAD mark about 10 mm from "
    "the secured pad, away from home. Verify the pad and backing are secure. "
    "Identify the mark you are actually using. Leave power OFF until the pull-ready prompt.")

SEARCH_FIXTURE = "socket6-y-search-fixture"
PROMPTS[SEARCH_FIXTURE] = ("Keep motor power OFF. Verify Y on J13, J4 empty, J29 connected. "
    "Press J29 for one second and release for one second. Verify the padded stop is secure and "
    "can take full load for a 30 mm command. Confirm with Y, leaving motor power OFF.")


def open_gate(db, session, run, stage, max_seconds):
    now = hil.hil_clock()
    with db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("""CREATE TABLE IF NOT EXISTS motion_2019_gates(
            session TEXT, stage TEXT, run INTEGER, nonce TEXT, opened REAL, deadline REAL,
            answer TEXT, answered REAL, PRIMARY KEY(session,stage))""")
        state, close, boot, expiry = db.execute(
            "SELECT state,close_requested,boot,expires FROM sessions WHERE id=?", (session,)).fetchone()
        recovery = stage in ("recovery", "print-recovery", "socket6-recovery", "six-recovery")
        deadline = min(now + max_seconds, expiry - (340 if recovery else 600))
        if ((stage not in PROMPTS and not y_search.parse_gate(stage)) or boot != hil.hil_boot_id() or now >= deadline
                or state != ("closing" if recovery else "open") or (close and not recovery)):
            raise ValueError(f"Cannot open {stage} confirmation")
        db.execute("INSERT INTO motion_2019_gates VALUES(?,?,?,?,?,?,NULL,NULL)",
                   (session, stage, run, secrets.token_hex(8), now, deadline))


def gate_status(db, session, stage):
    row = db.execute("""SELECT g.answer,g.deadline,s.state,s.close_requested,s.boot
        FROM motion_2019_gates g JOIN sessions s ON s.id=g.session
        WHERE g.session=? AND g.stage=?""", (session, stage)).fetchone()
    recovery = stage in ("recovery", "print-recovery", "socket6-recovery", "six-recovery")
    if (not row or hil.hil_clock() >= row[1] or row[4] != hil.hil_boot_id()
            or row[2] != ("closing" if recovery else "open")
            or (row[3] and not recovery)):
        return "expired"
    return row[0] or "pending"


def answer_gate(db, session, run, stage, nonce, affirmative):
    answer = "confirmed" if affirmative is True else "denied" if affirmative is False else affirmative
    valid = {"confirmed", "denied"}
    if stage == Y_FOAM_OBSERVE:
        valid.update(FOAM_OBSERVATIONS)
    trial = y_search.parse_gate(stage)
    if trial and stage.endswith("-observe"):
        valid = set(trial.observations.values())
    if stage in MARK_ANSWERS:
        valid = {MARK_ANSWERS[stage], "denied"}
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
    if stage == Y_FOAM_OBSERVE and status in FOAM_OBSERVATIONS:
        return dict(gate_receipt(db, session, stage, expected=status), observation=FOAM_OBSERVATIONS[status])
    trial = y_search.parse_gate(stage)
    if trial and stage.endswith("-observe") and status in trial.observations.values():
        return dict(gate_receipt(db, session, stage, expected=status), observation=status)
    if stage in MARK_ANSWERS and status == MARK_ANSWERS[stage]:
        return dict(gate_receipt(db, session, stage, expected=status), mark=status)
    if status != "confirmed":
        raise ValueError(f"Operator {stage} confirmation {status}")
    return gate_receipt(db, session, stage)


def gate_receipt(db, session, stage, *, expected="confirmed"):
    row = db.execute("SELECT run,nonce,opened,deadline,answer,answered FROM motion_2019_gates "
                     "WHERE session=? AND stage=?", (session, stage)).fetchone()
    if row is None:
        raise ValueError(f"Missing {stage} confirmation")
    run, nonce, opened, deadline, answer, answered = row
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
                    choices = "Y/M/F/L/S/N" if stage == Y_FOAM_OBSERVE else "Y/N"
                    trial = y_search.parse_gate(stage)
                    observing = bool(trial and stage.endswith("-observe"))
                    mark = MARK_ANSWERS.get(stage)
                    if mark:
                        choices = mark.upper() + " or N"
                    if observing:
                        choices = "/".join(trial.observations).upper()
                    prompt = y_search.prompt(trial, stage.split("-")[-1]) if trial else PROMPTS[stage]
                    instruction = ("Type Y to confirm or N to decline, then press Enter."
                                   if choices == "Y/N" else f"Enter {choices} and press Enter.")
                    retry = "Please enter Y or N." if choices == "Y/N" else f"Please enter {choices}."
                    print(f"{prompt}\n{instruction}", flush=True)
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
                            observed = None
                            if mark:
                                if reply == mark.encode():
                                    observed = mark
                                elif reply not in (b"n", b"no", b"abort"):
                                    print(retry, flush=True)
                                    continue
                            if stage == Y_FOAM_OBSERVE:
                                observed = {b"s": "stalled", b"l": "carriage_stopped", b"f": "failed_start", b"m": "missed"}.get(reply)
                            if observing:
                                observed = trial.observations.get(reply.decode("ascii", errors="replace"))
                                if not observed:
                                    print(f"{prompt}\n{retry}", flush=True)
                                    continue
                            if not line.endswith(b"\n") or not (observed or affirmative or reply in (b"n", b"no", b"abort")):
                                print(retry, flush=True)
                                continue
                            answer_gate(db, session, run, stage, nonce, observed or affirmative)
                            print("Recorded." if observing or (mark and observed == mark) or stage == Y_FOAM_OBSERVE else "Confirmed." if affirmative else "Declined.", flush=True)
                            break
                    except ValueError as exc:
                        print(exc, flush=True)
                    if stage in ("recovery", "print-recovery", "socket6-recovery", "six-recovery"):
                        return
            time.sleep(0.2)


MOTION_IDS = [1006, 1041, 2012, 2013, 2015, 2016]
GUARD_STAGES = [
    ("sg_ready_24_20_16", MOTION_IDS[:2]),
    *((f"sg_clear_{test}", MOTION_IDS[:i+1]) for i, test in enumerate(MOTION_IDS) if i >= 2),
    ("sg_clear_end", MOTION_IDS),
]


# HOME_XY backs off by one quarter of the app's 1000-unit request.
_HOME_POSITION = 250
_ANCHOR_Y = 500
_DX, _DY = 44000 - _HOME_POSITION, 34000 - _ANCHOR_Y
_COMBINED = [("X+", _DX, 0), ("X-", _DX, 0), ("Y+", 0, _DY),
             ("Y-", 0, _DY), ("XY+", _DX, _DY), ("XY-", _DX, _DY)]
TIMING_LEGS = [("isolated " + label, x, y) for label, x, y in _COMBINED] + _COMBINED
# Cumulative long legs before each home. No intermediate home in the last six.
TIMING_HOMES = [("reference", 0), ("baseline_2", 0), ("baseline_3", 0),
                ("after_x", 2), ("after_y", 4), ("after_xy", 6),
                ("after_combined", 12), ("immediate_repeat", 12)]
TIMING_IDS = [1006, 1041]
for _index, (_, _legs) in enumerate(TIMING_HOMES):
    _previous = TIMING_HOMES[_index - 1][1] if _index else 0
    TIMING_IDS.extend([2087, 2088, 2088, 2088, 2089] * (_legs - _previous) + [2097])
TIMING_IDS.append(2097)
TIMING_STAGES = [("sg_ready_24_20_16", TIMING_IDS[:2]), ("sg_clear_end", TIMING_IDS)]


def verify_profile(rows, guarded, *, timing=False):
    builds = [r["metrics"] for r in rows if r["test_id"] == 1006]
    if (len(builds) != 1 or (builds[0].get("sg_xyz") != 1 if guarded else "sg_xyz" in builds[0])
            or ("sg_timing" in builds[0]) != timing
            or (timing and (not guarded or builds[0].get("sg_timing") != 1 or builds[0].get("service_2019") != 0))):
        raise ValueError("Wrong StallGuard profile for this fixture")


def _timing_row(row, name, keys, **expected):
    values = row["metrics"]
    if (row["name"] != name or set(values) != set(keys.split()) | set(expected)
            or any(type(v) is not int or not 0 <= v <= 0xffffffff for v in values.values())
            or any(values[k] != v for k, v in expected.items())):
        raise ValueError(f"Invalid 2097 {name} evidence")
    return values


def _timing_leg(leg, rows, label, dx, dy):
    edges = max(dx, dy)
    move = _timing_row(rows[0], "xy_step_move", "peak end late", leg=leg, x=dx, y=dy,
                       hz=40000, acc=140000, arr=2249, cpu=180000000, tim=90000000, irq=edges)
    timer = _timing_row(rows[4], "xy_step_timer", "r pending rp delay miss slack",
                        leg=leg, guard=1125, decisions=edges-1)
    phases = {}
    first, restarts, peak = 1, 0, 0
    for i, (name, count) in enumerate(zip(("accel", "cruise", "decel"), (10000, edges-20000, 10000))):
        p = _timing_row(rows[i+1], "xy_step_phase", "ticks cy lo hi sum max r first last cmin cmax",
                        leg=leg, p=i, n=count-int(i == 0), irq=count-int(i == 2))
        if (not 0 < p["lo"] * p["n"] <= p["cy"] <= p["hi"] * p["n"]
                or not 0 < p["max"] <= p["sum"] <= p["max"] * p["irq"]
                or p["ticks"] < 2250 * p["n"] or (i == 1 and p["ticks"] != 2250 * p["n"])
                or (not p["r"] and (p["first"] or p["last"]))
                or (p["r"] and not first <= p["first"] <= p["last"] < first+p["irq"])
                or p["r"] > p["last"] - p["first"] + 1 or p["cmin"] > p["cmax"]):
            raise ValueError("Inconsistent STEP interval, IRQ or restart evidence")
        first += count
        restarts += p["r"]
        peak = max(peak, p["max"])
        phases[name] = dict(intervals=p["n"], planned_us=p["ticks"]/90/p["n"],
                            measured_us=p["cy"]/180/p["n"], rate_hz=180000000*p["n"]/p["cy"],
                            min_us=p["lo"]/180, max_us=p["hi"]/180,
                            irq_mean_us=p["sum"]/180/p["irq"], irq_peak_us=p["max"]/180,
                            decision_min_ticks=p["cmin"], decision_max_ticks=p["cmax"],
                            restarts=p["r"], first_restart=p["first"], last_restart=p["last"])
    if (peak != move["peak"] or not move["end"] or timer["r"] != restarts
            or bool(timer["delay"]) != bool(restarts) or timer["rp"] > min(restarts, timer["pending"])
            or max(timer["pending"], timer["miss"]) >= edges or move["late"] > edges):
        raise ValueError("Inconsistent move totals")
    # The capture remains useful when timing is bad. Flag, don't discard,
    # departures from the legacy 2097 1% time tolerance at cruise.
    cruise_error = phases["cruise"]["measured_us"] / 25 - 1
    return dict(leg=label, phases=phases, restart_count=restarts, pending=timer["pending"],
                pending_restarts=timer["rp"], max_restart_delay_us=timer["delay"]/180,
                terminal_irq_us=move["end"]/180, late_entries=move["late"],
                deadline_misses=timer["miss"], min_slack_us=timer["slack"]/90,
                cruise_error_pct=100*cruise_error, cruise_outside_1pct=abs(phases["cruise"]["measured_us"] - 25) > .25)


def timing_measurements(rows):
    """Decode measurements independently of the session verdict, including a failed final score."""
    if [r["test_id"] for r in rows] != TIMING_IDS:
        raise ValueError("Incomplete or reordered 2097 measurements")
    samples, legs = [], []
    offset = 2
    for seq, (stage, count) in enumerate(TIMING_HOMES, 1):
        while len(legs) < count:
            i = len(legs)
            legs.append(_timing_leg(i+1, rows[offset:offset+5], *TIMING_LEGS[i]))
            offset += 5
        row = rows[offset]
        offset += 1
        m = row["metrics"]
        if (row["name"] != "xy_timing_home" or row["pass"] is not True
                or set(m) != set("seq legs xs xr xc xf xg ys yr yc yf yg".split())
                or any(type(v) is not int for v in m.values())
                or (m["seq"], m["legs"]) != (seq, count)
                or (m["xs"], m["ys"]) != (_HOME_POSITION, _ANCHOR_Y if 4 <= seq <= 7 else _HOME_POSITION)):
            raise ValueError("Invalid 2097 home order or start position")
        sample = dict(stage=stage, legs=count)
        for axis in ("x", "y"):
            start, raw, confirmed, stopped, generation = (m[axis + k] for k in "srcfg")
            if (not -(2**31) <= stopped <= confirmed <= raw < 2**31
                    or not 0 < generation <= 0xffffffff
                    or (samples and generation <= samples[-1][axis]["generation"])):
                raise ValueError("Invalid or stale fine-home evidence")
            sample[axis] = dict(start=start, raw=raw, confirmed=confirmed, stopped=stopped,
                                generation=generation, debounce_travel=raw-confirmed,
                                stop_travel=confirmed-stopped)
            reference = samples[0][axis] if samples else sample[axis]
            for key in ("raw", "confirmed", "stopped"):
                sample[axis][key+"_delta"] = sample[axis][key] - reference[key]
        samples.append(sample)
    spans = {}
    for axis in ("x", "y"):
        baseline = [s[axis]["stopped"] for s in samples[:3]]
        spans[axis] = max(baseline) - min(baseline)
    home = _timing_row(rows[offset], "xy_timing_capture", "xd yd", legs=len(TIMING_LEGS))
    if any(home[a+"d"] != abs(samples[-2][a]["stopped_delta"]) for a in ("x", "y")):
        raise ValueError("2097 combined drift does not match signed home readings")
    within = max(spans.values()) <= 25 and all(
        abs(s[a]["stopped_delta"]) <= 25 for s in samples[3:] for a in ("x", "y"))
    return dict(legs=legs, home=home, homes=samples, baseline_span=spans, within_limit=within)


def analyze_timing(raw):
    validate_attended_handshake(raw)
    rows = raw["results"]
    verify_profile(rows, True, timing=True)
    markers = [c["details"] for c in raw["host_checks"] if c["name"] == "gantry_stallguard"]
    stopped = [c["details"] for c in raw["host_checks"] if c["name"] == "service_motion_stopped"]
    if (raw["profile"] != "FULL" or raw["aborted"] is not False or raw.get("reset_report")
            or raw.get("startup_reset_report") or raw.get("operator_interactions")
            or raw["summary"] != dict(total=len(TIMING_IDS), passed=len(TIMING_IDS), failed=0)
            or [r["test_id"] for r in rows] != TIMING_IDS or any(r["pass"] is not True for r in rows)
            or markers != [dict(run_id=raw["run_id"], stage=s, prior_ids=p) for s, p in TIMING_STAGES]
            or stopped != [dict(run_id=raw["run_id"])]):
        raise ValueError("Missing guarded 2097 run or standstill witness")
    measurements = timing_measurements(rows)
    if not measurements["within_limit"]:
        raise ValueError("Excessive XY rehome drift")
    return dict(run_id=raw["run_id"], boot=contract.safe_boot_count(raw),
                build_stamp=contract.pilot_live_stamp(raw, rows[0]["metrics"]["build_epoch"]),
                **measurements, stallguard=dict(xr=24, xl=24, y=20, z=16, trips=0),
                timing_alert=any(l["cruise_outside_1pct"] or l["pending"] or l["deadline_misses"]
                                 for l in measurements["legs"]))


def analyze(raw, *, stallguard=None):
    validate_attended_handshake(raw)
    rows = raw["results"]
    if stallguard is None:  # Offline replay. Live callers bind the expected profile to the artifact.
        stallguard = any("sg_xyz" in r["metrics"] for r in rows if r["test_id"] == 1006)
    verify_profile(rows, stallguard)
    markers = [row["details"] for row in raw["host_checks"] if row["name"] == "gantry_stallguard"]
    expected = [dict(run_id=raw["run_id"], stage=stage, prior_ids=prior) for stage, prior in GUARD_STAGES]
    if markers != (expected if stallguard else []):
        raise ValueError("Missing or inconsistent StallGuard motion evidence")
    ids = [r["test_id"] for r in rows]
    if (ids != MOTION_IDS or raw["profile"] != "FULL"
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
    result = dict(run_id=raw["run_id"], session=clearance["session"], clearance=clearance,
                  boot=contract.safe_boot_count(raw), build_stamp=contract.pilot_live_stamp(raw, stamp))
    if stallguard:
        result["stallguard"] = dict(sgthrs={"xr": 24, "xl": 24, "y": 20, "z": 16},
                                    cleared=ids[2:], trips=0, uart_idle=True)
    return result


if __name__ == "__main__":
    operator_console(sys.argv[1])
