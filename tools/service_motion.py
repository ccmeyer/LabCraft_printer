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
    from . import hil_pilot_contract as contract, pi_hil_session as hil
    from .pressure_cadence_report import validate_attended_handshake
else:
    import hil_pilot_contract as contract
    import pi_hil_session as hil
    from pressure_cadence_report import validate_attended_handshake


PROMPTS = {
    "print-fixture": "Verify the familiar head, fluid and plate, calibrated rack and plate positions, clear travel and safe venting. Keep motor power inhibited until the app opens. Enable it yourself when ready to home.",
    "print-recovery": "Verify the app has closed, the head is unloaded, pressure is vented to ambient, axes are stationary, Z is safe, motor power is inhibited and reset is safe.",
    "six-pressure": "Verify BOTH sensors connected, both outlets vent freely with no heads, pressure at ambient, P/R home travel clear, Z independently supported and gantry clear. Switch motor power ON only when safe for regulator homes and ten open-air print/refuel pairs.",
    "six-recovery": "Switch motor power OFF. Verify both channels vented to ambient, axes stationary, Z supported, Pi and Octopus logic ON and reset safe. Keep motor power OFF after restoration.",
    "fixture": "Verify the empty gripper, head-free, plate-free full XYZ travel and that Z is safe if holding torque drops anywhere. Enable motor power only when clear.",
    "long-z": "Verify Z is up and the entire Z travel at X=43000, Y=13000 is clear to 80000 steps.",
    "recovery": "Physically verify all axes are stationary, Z is supported, motor power is inhibited and reset is safe.",
}


RECOVERY_GATES = frozenset(("recovery", "print-recovery", "six-recovery"))


def open_gate(db, session, run, stage, max_seconds):
    now = hil.hil_clock()
    with db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("""CREATE TABLE IF NOT EXISTS motion_2019_gates(
            session TEXT, stage TEXT, run INTEGER, nonce TEXT, opened REAL, deadline REAL,
            answer TEXT, answered REAL, PRIMARY KEY(session,stage))""")
        state, close, boot, expiry = db.execute(
            "SELECT state,close_requested,boot,expires FROM sessions WHERE id=?", (session,)).fetchone()
        recovery = stage in RECOVERY_GATES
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
    recovery = stage in RECOVERY_GATES
    if (not row or hil.hil_clock() >= row[1] or row[4] != hil.hil_boot_id()
            or row[2] != ("closing" if recovery else "open")
            or (row[3] and not recovery)):
        return "expired"
    return row[0] or "pending"


def answer_gate(db, session, run, stage, nonce, affirmative):
    answer = "confirmed" if affirmative is True else "denied" if affirmative is False else affirmative
    valid = {"confirmed", "denied"}
    if stage not in PROMPTS or answer not in valid:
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
                    if stage not in PROMPTS:
                        raise ValueError("Retired operator prompt. Use the original session for recovery.")
                    prompt = PROMPTS[stage]
                    instruction = "Type Y to confirm or N to decline, then press Enter."
                    retry = "Please enter Y or N."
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
                            if not line.endswith(b"\n") or not (affirmative or reply in (b"n", b"no", b"abort")):
                                print(retry, flush=True)
                                continue
                            answer_gate(db, session, run, stage, nonce, affirmative)
                            print("Confirmed." if affirmative else "Declined.", flush=True)
                            break
                    except ValueError as exc:
                        print(exc, flush=True)
                    if stage in RECOVERY_GATES:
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
HOME_REPEATS = 10
# Build, boot, settling home, measured homes, then the signed-span score.
HOME_IDS = [1006, 1041] + [2097] * (HOME_REPEATS + 2)
HOME_STAGES = [("sg_ready_24_20_16", HOME_IDS[:2]), ("sg_clear_end", HOME_IDS)]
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


def _append_home(samples, row, seq, count, stage, start_xy):
    m = row["metrics"]
    if (row["name"] != "xy_timing_home" or row["pass"] is not True
            or set(m) != set("seq legs xs xr xc xf xg ys yr yc yf yg".split())
            or any(type(v) is not int for v in m.values())
            or (m["seq"], m["legs"]) != (seq, count)
            or (start_xy is not None and (m["xs"], m["ys"]) != start_xy)):
        raise ValueError("Invalid 2097 home order or start position")
    sample = dict(stage=stage, legs=count)
    for axis in ("x", "y"):
        start, raw, confirmed, stopped, generation = (m[axis + k] for k in "srcfg")
        if (not -(2**31) <= start < 2**31 or not -(2**31) <= stopped <= confirmed <= raw < 2**31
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


def repeat_measurements(raw):
    rows = raw["results"]
    traces = [c["details"] for c in raw["host_checks"] if c["name"] == "xy_home_trace"]
    if [r["test_id"] for r in rows] != HOME_IDS or len(traces) != 4 * (HOME_REPEATS + 1):
        raise ValueError("Incomplete repeated-home inventory")
    samples = []
    for seq, row in enumerate(rows[2:-1]):
        pair = samples if seq else []
        _append_home(pair, row, seq, 0, f"repeat_{seq}" if seq else "settle",
                     (_HOME_POSITION, _HOME_POSITION) if seq else None)
        if not seq:
            settling = pair[0]
        for index, axis in enumerate(("x", "y")):
            start = 4 * seq + 2 * index
            witnesses = traces[start:start+2]
            if any(t["run_id"] != raw["run_id"] or t["seq"] != seq for t in witnesses):
                raise ValueError("Wrong home cycle or run ID")
            home, move = [t["metrics"] for t in witnesses]
            reading = pair[-1][axis]
            required = dict(kind="progress", axis=axis)
            for evidence, expected in (
                (home, dict(required, stage="gantry_home", phase="backoff", why="ok", ok=1,
                            done=1, sw0=0, sw1=0, fs=1, seen=1, sat=0)),
                (move, dict(required, stage="gantry_move", pos0=reading["start"], pos1=_HOME_POSITION,
                            cmd=_HOME_POSITION, toward=0, start=0, term=1, fail=0, to=0)),
            ):
                if any(type(evidence.get(k)) is not type(v) or evidence[k] != v for k, v in expected.items()):
                    raise ValueError(f"Invalid {axis} home or switch release on cycle {seq}")
            if (seq and reading["generation"] <= settling[axis]["generation"]) or any(
                    type(home.get(k)) is not int or not 0 <= home[k] <= 0xffffffff
                    for k in ("ms", "cand", "conf", "rej", "leg_ms")):
                raise ValueError("Invalid generation or debounce counters")
            reading.update(elapsed_ms=home["ms"], release=move["pos1"], candidates=home["cand"],
                           confirmed_count=home["conf"], rejected=home["rej"])
    spans = {}
    for axis in ("x", "y"):
        values = [sample[axis]["stopped"] for sample in samples]
        spans[axis] = max(values) - min(values)
    score = _timing_row(rows[-1], "xy_timing_capture", "xd yd", legs=0)
    if any(score[axis+"d"] != spans[axis] for axis in ("x", "y")):
        raise ValueError("Repeated-home spans disagree with MCU")
    return dict(settling=settling, homes=samples, span=spans, within_limit=max(spans.values()) <= 25)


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
        start_xy = (_HOME_POSITION, _ANCHOR_Y if 4 <= seq <= 7 else _HOME_POSITION)
        _append_home(samples, row, seq, count, stage, start_xy)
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


def analyze_timing(raw, *, home_only=False):
    inventory, stages = (HOME_IDS, HOME_STAGES) if home_only else (TIMING_IDS, TIMING_STAGES)
    validate_attended_handshake(raw)
    rows = raw["results"]
    verify_profile(rows, True, timing=True)
    markers = [c["details"] for c in raw["host_checks"] if c["name"] == "gantry_stallguard"]
    stopped = [c["details"] for c in raw["host_checks"] if c["name"] == "service_motion_stopped"]
    if (raw["profile"] != "FULL" or raw["aborted"] is not False or raw.get("reset_report")
            or raw.get("startup_reset_report") or raw.get("operator_interactions")
            or raw["summary"] != dict(total=len(inventory), passed=len(inventory), failed=0)
            or [r["test_id"] for r in rows] != inventory or any(r["pass"] is not True for r in rows)
            or markers != [dict(run_id=raw["run_id"], stage=s, prior_ids=p) for s, p in stages]
            or stopped != [dict(run_id=raw["run_id"])]):
        raise ValueError("Missing guarded 2097 run or standstill witness")
    measurements = repeat_measurements(raw) if home_only else timing_measurements(rows)
    if not measurements["within_limit"]:
        raise ValueError("Excessive XY rehome drift")
    report = dict(run_id=raw["run_id"], boot=contract.safe_boot_count(raw),
                build_stamp=contract.pilot_live_stamp(raw, rows[0]["metrics"]["build_epoch"]),
                  **measurements, stallguard=dict(xr=24, xl=24, y=20, z=16, trips=0))
    if not home_only:
        report["timing_alert"] = any(leg["cruise_outside_1pct"] or leg["pending"] or leg["deadline_misses"]
                                     for leg in measurements["legs"])
    return report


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
