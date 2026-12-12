"""Single-use Pi collector for the attended LC-001 open-air 2104 fixture."""

from contextlib import closing
import json
import os
from pathlib import Path
import secrets
import sqlite3
import sys

if __package__:
    from . import service_motion
    from . import hil_pilot_contract as contract, pi_hil_session as hil, run_selftest as uart
else:
    import service_motion
    import hil_pilot_contract as contract
    import pi_hil_session as hil
    import run_selftest as uart


def issue(owner, stamp, boot, prior_run, *, motion=False, envelope=False, socket6_motor=False, socket6_sweep=False, socket6_diag=False, socket6_y=False, y_start_in_contact=False, search_trial=None, y_free=False, stallguard=False, timing=False, six=False):
    if timing and not (stallguard and motion):
        raise ValueError("2097 requires a guarded motion permit")
    if stallguard and (not envelope or socket6_motor or search_trial is not None):
        raise ValueError("StallGuard requires a gantry fixture")
    if six:
        if (motion != envelope or envelope != stallguard or timing or socket6_motor or socket6_sweep or
                socket6_diag or socket6_y or y_start_in_contact or search_trial is not None or y_free):
            raise ValueError("Conflicting six-driver fixture")
        ready = service_motion.gate_receipt(owner.conn, owner.id, "fixture" if motion else "six-pressure")
        if ready["run_id"] != prior_run or owner.clock() >= ready["deadline"]:
            raise ValueError("Stale six-driver fixture confirmation")
    token = os.urandom(32).hex()
    with owner.conn:
        owner.conn.execute("""CREATE TABLE IF NOT EXISTS pressure_trains(
            session TEXT PRIMARY KEY, token TEXT UNIQUE NOT NULL, stamp TEXT NOT NULL,
            mcu_boot INTEGER NOT NULL, prior_run INTEGER NOT NULL, owner_pid INTEGER NOT NULL, state TEXT NOT NULL)""")
        if y_free and (not socket6_y or y_start_in_contact or search_trial is not None):
            raise ValueError("Conflicting free-space Y permit")
        if search_trial is not None:
            if not socket6_y or y_start_in_contact:
                raise ValueError("Conflicting Y search permit")
            trial = search_trial
            ready = service_motion.gate_receipt(owner.conn, owner.id, trial.gate("ready"))
            if ready["run_id"] != prior_run or owner.clock() >= ready["deadline"]:
                raise ValueError("Stale Y search fixture confirmation")
            owner.conn.execute("""CREATE TABLE IF NOT EXISTS y_search_pulls(
                session TEXT, number INTEGER, threshold INTEGER, fixture TEXT, token TEXT UNIQUE,
                prior_run INTEGER, full_run INTEGER, PRIMARY KEY(session,number), UNIQUE(session,prior_run), UNIQUE(session,full_run))""")
            if trial.number > 1:
                last = owner.conn.execute("""SELECT threshold,fixture,token FROM y_search_pulls
                    WHERE session=? AND number=? AND full_run=?""", (owner.id, trial.number-1, prior_run)).fetchone()
                if not last:
                    raise ValueError("Missing preceding Y pull")
                previous = service_motion.y_search.Trial(trial.number-1, last[0], last[1])
                stage = previous.gate("observe")
                # The prior answer may have aged out while repositioning. Check its original time-bound receipt.
                row = owner.conn.execute("SELECT answer FROM motion_2019_gates WHERE session=? AND stage=?",
                                         (owner.id, stage)).fetchone()
                if (not row or row[0] not in previous.observations.values()
                    or service_motion.gate_receipt(owner.conn, owner.id, stage, expected=row[0])["run_id"] != prior_run):
                    raise ValueError("Missing preceding Y observation")
                changed = owner.conn.execute("""DELETE FROM pressure_trains WHERE session=? AND token=?
                    AND state='started' AND stamp=? AND mcu_boot=? AND owner_pid=?""",
                    (owner.id, last[2], stamp, boot, os.getpid()))
                if changed.rowcount != 1:
                    raise ValueError("Y permit continuity changed")
            digest = hil.hil_digest("ys:" + token)
            owner.conn.execute("INSERT INTO y_search_pulls VALUES(?,?,?,?,?,?,NULL)",
                               (owner.id, trial.number, trial.threshold, trial.fixture, digest, prior_run))
            owner.conn.execute("INSERT INTO pressure_trains VALUES(?,?,?,?,?,?,'issued')",
                               (owner.id, digest, stamp, boot, prior_run, os.getpid()))
            return token
        if socket6_y:
            stage = service_motion.Y_CONTACT_READY if y_start_in_contact else service_motion.Y_FOAM_READY
            if y_free:
                stage = service_motion.Y_FREE_READY
            ready = service_motion.gate_receipt(owner.conn, owner.id, stage)
            if ready["run_id"] != prior_run or (y_free and owner.clock() >= ready["deadline"]):
                raise ValueError("Y fixture readiness belongs to a different run")
        # The session primary key permits only one train, even after an interrupted START.
        prefix = (TimingSession.token_prefix if timing else StallGuardSession.token_prefix if stallguard else "yfree:" if y_free else "2750:" if socket6_y
                  else "2740:" if socket6_diag else "2710:" if socket6_sweep else "2196:" if socket6_motor
                  else "2019:" if envelope else "2002:" if motion else "")
        if six:
            prefix = SixMotionSession.token_prefix if motion else SixPressureSession.token_prefix
        owner.conn.execute("INSERT INTO pressure_trains VALUES(?,?,?,?,?,?,'issued')",
                           (owner.id, hil.hil_digest(prefix + token), stamp, boot, prior_run, os.getpid()))
    return token


SIX_AXES = ("z", "y", "xr", "xl", "p", "r")
PRESSURE_IDS = [1006, 1041, 2148, 2104, *range(2150, 2170)]


def verify_six_build(rows, expected):
    builds = [r["metrics"] for r in rows if r["test_id"] == 1006]
    if len(builds) != 1 or ("uart6" in builds[0]) != expected:
        raise ValueError("Unexpected six-driver build")
    if expected and (any(builds[0].get(k) != 1 for k in ("uart6", "sg_xyz", "attended_2104", "service_2019"))
                     or "sg_timing" in builds[0]):
        raise ValueError("Incomplete six-driver capabilities")


def valid_checkout(metrics):
    # Each packed word holds the initial and final eight-bit IFCNT.
    return (metrics.get("kind") == "progress" and metrics.get("stage") == "uart6_ready"
            and all(type(metrics.get(k)) is int and 0 < metrics[k] <= 0xffffffff
                    for k in ("ms", "irq", "cycles", "tx"))
            and metrics["tx"] == 6 * 26
            and all(type(metrics.get(k)) is int and 0 <= metrics[k] <= 65535 and
                    (metrics[k] & 255) == ((metrics[k] >> 8) + 6) % 256 for k in SIX_AXES))


def verify_six_report(raw, motion):
    verify_six_build(raw["results"], True)
    ids = service_motion.MOTION_IDS if motion else PRESSURE_IDS
    checks = [c for c in raw["host_checks"] if c["name"] == "six_driver_uart"]
    if (len(checks) != 2 or [r["test_id"] for r in raw["results"]] != ids or
            any(c["pass"] is not True or c["details"]["run_id"] != raw["run_id"] or
                c["details"]["prior_ids"] != prior for c, prior in zip(checks, (ids[:2], ids))) or
            not valid_checkout(checks[0]["details"]["metrics"]) or
            checks[1]["details"]["metrics"] != dict(kind="progress", stage="uart6_idle")):
        raise ValueError("Incomplete six-driver UART evidence")
    metrics = checks[0]["details"]["metrics"]
    return dict(ifcnt={k: [metrics[k] >> 8, metrics[k] & 255] for k in SIX_AXES},
                setup_ms=metrics["ms"], transfers=metrics["tx"], interrupts=metrics["irq"],
                irq_cycles=metrics["cycles"], idle=True)


class PressureSession:
    six = False
    selector = 2149
    capability = "attended_2104"
    probe_name = "pressure_session_probe"
    ready_stage = "pressure_session_ready"
    permit_env = "LABCRAFT_PRESSURE_PERMIT"
    filename = "pressure-report.json"
    token_prefix = ""

    def __init__(self, db, session, token):
        self.db, self.session = db, session
        self.permit_digest = hil.hil_digest(self.token_prefix + token)
        row = db.execute("SELECT stamp,mcu_boot,prior_run,owner_pid FROM pressure_trains WHERE session=? AND token=?",
                         (session, self.permit_digest)).fetchone()
        if row is None:
            raise ValueError("Missing owner permit for the selected attended fixture")
        self.stamp, self.boot, self.prior_run, self.owner_pid = row
        self.probe_run = None
        self.confirmed = False
        self.full_run = None

    def new_run_id(self):
        run = secrets.randbits(32)
        while run in (0, self.prior_run, self.probe_run):
            run = secrets.randbits(32)
        return run

    def allowed(self):
        row = self.db.execute("SELECT state,close_requested,boot,expires FROM sessions WHERE id=?",
                              (self.session,)).fetchone()
        return bool(row and os.getppid() == self.owner_pid and row[0] == "open" and not row[1] and row[2] == hil.hil_boot_id()
                    and hil.hil_clock() < row[3] - 600)

    def guarded_write(self, write, frame):
        # Serialize a wire operation against the owner's durable close signal.
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            if not self.allowed():
                return False
            if write(frame) != len(frame):
                raise OSError("Incomplete UART write")
        return True

    def bind_full_run(self, run):
        pass

    def start(self, write, frame, run, profile):
        if not run or run in (self.prior_run, self.probe_run) or profile not in ("SAFE", "FULL"):
            raise ValueError("Invalid pressure run identity or profile")
        if profile == "FULL" and self.probe_run is None:
            raise ValueError("Missing verified SAFE selector probe")
        before, after = ("issued", "probing") if profile == "SAFE" else ("probing", "started")
        with self.db:
            if not self.allowed() or self.db.execute(
                    "UPDATE pressure_trains SET state=? WHERE session=? AND state=? AND token=?",
                    (after, self.session, before, self.permit_digest)).rowcount != 1:
                raise ValueError("Pressure request already used or closed")
            if profile == "FULL":
                self.bind_full_run(run)
        # Commit consumption before sending, including when write outcome is uncertain.
        if not self.guarded_write(write, frame):
            raise ValueError("Pressure session revoked or expired before START")
        if profile == "FULL":
            self.full_run = run

    def witnesses(self, rows):
        raw = {"results": rows}
        contract.pilot_live_stamp(raw, self.stamp)
        verify_six_build(rows, self.six)
        if contract.safe_boot_count(raw) != self.boot or rows[0]["metrics"].get(self.capability) != 1:
            raise ValueError("Changed MCU boot or unsupported attended selector")

    def accept_probe(self, raw):
        rows = raw["results"]
        if (raw["profile"] != "SAFE" or raw["aborted"] is not False or raw.get("reset_report")
                or raw.get("startup_reset_report") or raw["summary"] != dict(total=3, passed=3, failed=0)
                or [r["test_id"] for r in rows] != [1006, 1041, self.selector] or not all(r["pass"] is True for r in rows)
                or rows[-1]["name"] != self.probe_name or rows[-1]["metrics"] != dict(selector=self.selector, actuated=0)):
            raise ValueError("Missing non-actuating fixture capability probe")
        self.witnesses(rows)
        self.probe_run = raw["run_id"]

    def progress(self, write, run, stage, rows):
        if run != self.full_run:
            raise ValueError("Pressure progress belongs to another run")
        if not self.confirmed:
            if stage != self.ready_stage:
                return True
            if [row["test_id"] for row in rows] != [1006, 1041]:
                raise ValueError("Unexpected attended admission inventory")
            self.witnesses(rows)
            self.confirmed = True
        return self.guarded_write(write, uart.build_control(uart.CMD_RESUME, 0x7C, run))


class MotionSession(PressureSession):
    selector = 2002
    capability = "motion_2002"
    probe_name = "motion_session_probe"
    ready_stage = "motion_session_ready"
    permit_env = "LABCRAFT_MOTION_PERMIT"
    filename = "motion-report.json"
    token_prefix = "2002:"


class Socket6MotorSession(MotionSession):
    selector = 2196
    capability = "s6motor"
    probe_name = "socket6_motor_probe"
    ready_stage = "socket6_motor_ready"
    token_prefix = "2196:"


class Socket6SweepSession(MotionSession):
    selector = 2710
    capability = "s6sg"
    probe_name = "socket6_sg_probe"
    ready_stage = "socket6_sg_ready"
    token_prefix = "2710:"


class Socket6YSession(MotionSession):
    selector = 2750
    capability = "s6foam"
    probe_name = "socket6_y_probe"
    ready_stage = "socket6_y_ready"
    token_prefix = "2750:"

    def allowed(self):
        return super().allowed() and self.db.execute(
            "SELECT 1 FROM pressure_trains WHERE session=? AND token=?", (self.session, self.permit_digest)
        ).fetchone() is not None


class Socket6YFreeSession(Socket6YSession):
    selector = 0x8fff
    capability = "s6free"
    token_prefix = "yfree:"


class Socket6YSearchSession(Socket6YSession):
    capability = "s6search"
    token_prefix = "ys:"

    def __init__(self, db, session, token):
        super().__init__(db, session, token)
        row = db.execute("SELECT number,threshold,fixture FROM y_search_pulls WHERE session=? AND token=?",
                         (session, self.permit_digest)).fetchone()
        if not row:
            raise ValueError("Missing numbered Y search permit")
        self.selector = service_motion.y_search.Trial(*row).selector

    def bind_full_run(self, run):
        changed = self.db.execute("UPDATE y_search_pulls SET full_run=? WHERE session=? AND token=? AND full_run IS NULL",
                                  (run, self.session, self.permit_digest))
        if changed.rowcount != 1:
            raise ValueError("Numbered Y pull already consumed")


class Socket6DiagSession(MotionSession):
    selector = 2740
    capability = "s6diag"
    probe_name = "socket6_diag_probe"
    ready_stage = "socket6_diag_ready"
    token_prefix = "2740:"


class ServiceMotionSession(MotionSession):
    selector = 2019
    capability = "service_2019"
    probe_name = "service_motion_probe"
    token_prefix = "2019:"
    ready_stage = "service_motion_ready"
    stallguard = False
    timing = False
    stages = service_motion.GUARD_STAGES

    def witnesses(self, rows):
        super().witnesses(rows)
        service_motion.verify_profile(rows, self.stallguard, timing=self.timing)

    def __init__(self, db, session, token):
        super().__init__(db, session, token)
        self.stopped = False
        self.gate_requested = False
        self.clearance = None
        self.guard_index = 0

    def progress(self, write, run, stage, rows):
        if stage.startswith("sg_"):
            if (not self.stallguard or run != self.full_run or self.stopped or
                    self.guard_index >= len(self.stages) or
                    (stage, [r["test_id"] for r in rows]) != self.stages[self.guard_index] or
                    self.confirmed != (self.guard_index > 0) or any(r["pass"] is not True for r in rows)):
                return False
            self.guard_index += 1
            return True  # Evidence only. A marker cannot grant or renew motion.
        if self.stallguard:
            required = {self.ready_stage: 1, "service_z_travel_clear": 3, "service_z_confirmed": 3,
                        "service_motion_stopped": len(self.stages)}
            if stage in required and self.guard_index != required[stage]:
                return False
        if self.timing:
            if stage in ("service_z_travel_clear", "service_z_confirmed"):
                return False
            if stage == "service_motion_stopped":
                self.stopped = bool(run == self.full_run and self.confirmed and not self.stopped and
                                    [r["test_id"] for r in rows] == service_motion.TIMING_IDS)
                return self.stopped
        if stage == "service_motion_stopped":
            self.stopped = bool(run == self.full_run and self.confirmed and self.clearance and
                                self.clearance["mcu_confirmed"] and
                                [r["test_id"] for r in rows] == [1006, 1041, 2012, 2013, 2015, 2016])
            return self.stopped
        if self.stopped or not super().progress(write, run, stage, rows):
            return False
        if stage == "service_z_travel_clear":
            ids = [r["test_id"] for r in rows]
            if not self.confirmed or ids != [1006, 1041, 2012, 2013] or any(r["pass"] is not True for r in rows):
                return False
            if not self.gate_requested:
                service_motion.open_gate(self.db, self.session, run, "long-z", 60)
                self.gate_requested = True
            if self.clearance is None:
                status = service_motion.gate_status(self.db, self.session, "long-z")
                if status == "pending":
                    return True
                if status != "confirmed":
                    return False
                self.clearance = service_motion.gate_receipt(self.db, self.session, "long-z")
                self.clearance.update(prior_ids=ids, mcu_confirmed=False)
                return self.guarded_write(write, uart.build_control(uart.CMD_RESUME, 4, run))
        elif stage == "service_z_confirmed":
            if not self.clearance or self.clearance["mcu_confirmed"] or [r["test_id"] for r in rows] != [1006, 1041, 2012, 2013]:
                return False
            self.clearance["mcu_confirmed"] = True
        return True


class StallGuardSession(ServiceMotionSession):
    stallguard = True
    token_prefix = "sg2019:"


class SixCheckout:
    six = True
    ready = False
    idle = False

    def uart_marker(self, run, metrics, rows):
        ids = [row["test_id"] for row in rows]
        if run != self.full_run or self.idle or any(row["pass"] is not True for row in rows):
            return False
        if not self.ready:
            self.ready = (not self.confirmed and ids == [1006, 1041] and valid_checkout(metrics))
            return self.ready
        self.idle = (self.confirmed and metrics == dict(kind="progress", stage="uart6_idle")
                     and ids == self.inventory and getattr(self, "stopped", True))
        return self.idle

    def progress(self, write, run, stage, rows):
        # The checkout itself never grants or renews a lease.
        if stage.startswith("uart6_"):
            return False
        if self.idle or (not self.ready and (stage == self.ready_stage or stage.startswith("sg_"))):
            return False
        return super().progress(write, run, stage, rows)


class SixPressureSession(SixCheckout, PressureSession):
    inventory = PRESSURE_IDS
    token_prefix = "six2104:"


class SixMotionSession(SixCheckout, StallGuardSession):
    inventory = service_motion.MOTION_IDS
    token_prefix = "six2019:"


class TimingSession(StallGuardSession):
    selector = 2097
    timing = True
    stages = service_motion.TIMING_STAGES
    token_prefix = "sg2097:"
    capability = "sg_timing"
    probe_name = "xy_timing_probe"


def collect(session, directory, scope_type=PressureSession):
    uri = (hil.hil_control_root() / "sessions.sqlite").as_uri() + "?mode=rw"
    with closing(sqlite3.connect(uri, uri=True, timeout=0.25)) as db:
        scope = scope_type(db, session, os.environ.pop(scope_type.permit_env))
        for profile, filename in (("SAFE", "probe.json"), ("FULL", scope.filename)):
            path = directory / filename
            args = uart.build_parser().parse_args([
                "--profile", profile, "--port", contract.LC001_UART, "--fast-fail-on-missing-hello",
                "--checkpoint-reset", "--timeout-ms", "600000" if scope.selector in (2019, 2097) else "160000", "--out", str(path),
                *(["--skip-goodbye"] if profile == "SAFE" else []),
            ])
            result = uart.run(args, attended_pressure=scope)
            if result:
                return result
            if profile == "SAFE":
                scope.accept_probe(json.loads(path.read_bytes()))
        return 0 if scope.confirmed and (not scope.six or scope.idle) else 3


if __name__ == "__main__":
    scope_type = {(): PressureSession,
                  ("six-2019",): SixMotionSession, ("six-2104",): SixPressureSession, ("motion-2002",): MotionSession,
                  ("stallguard-2019",): StallGuardSession, ("stallguard-2097",): TimingSession,
                  ("motion-2019",): ServiceMotionSession, ("motion-socket6",): Socket6MotorSession,
                  ("socket6-free",): Socket6YFreeSession, ("socket6-search",): Socket6YSearchSession, ("socket6-y",): Socket6YSession, ("socket6-sweep",): Socket6SweepSession, ("socket6-diag",): Socket6DiagSession}[tuple(sys.argv[3:])]
    sys.exit(collect(sys.argv[1], Path(sys.argv[2]), scope_type))
