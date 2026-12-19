"""One fresh, single-use UART permit per attended train or motion test."""

from contextlib import closing
import json
import os
from pathlib import Path
import secrets
import sqlite3
import sys
import time

if __package__:
    from . import pressure_cadence_report, service_motion
    from . import hil_pilot_contract as contract, pi_hil_session as hil, run_selftest as uart
else:
    import pressure_cadence_report
    import service_motion
    import hil_pilot_contract as contract
    import pi_hil_session as hil
    import run_selftest as uart


def issue(owner, stamp, boot, prior_run, *, motion=False, envelope=False, ordinal=1, qualification=False,
          reduced_home=False, staged_home=None, performance=False):
    if reduced_home and (motion or envelope or ordinal not in (1, 2)):
        raise ValueError("Invalid reduced home train")
    prefix = f"home{ordinal % 2}-" if reduced_home else "qual-" if qualification else ""
    if performance:
        if motion or envelope or reduced_home or staged_home:
            raise ValueError("Unexpected performance fixture")
        prefix = "perf-"
    if staged_home is not None:
        contract.pressure_confirmation(ordinal, reduced_home, staged_home)
        if motion or envelope or qualification:
            raise ValueError("Mixed staged home scope")
        prefix = "limit1-" if staged_home == "refuel" else "limit0-"
    token = prefix + os.urandom(32).hex()
    with owner.conn:
        owner.conn.execute("""CREATE TABLE IF NOT EXISTS pressure_trains(
            session TEXT PRIMARY KEY, token TEXT UNIQUE NOT NULL, stamp TEXT NOT NULL,
            mcu_boot INTEGER NOT NULL, prior_run INTEGER NOT NULL, owner_pid INTEGER NOT NULL, state TEXT NOT NULL)""")
        digest = hil.hil_digest(("2019:" if envelope else "2002:" if motion else "") + token)
        if ordinal == 1:
            owner.conn.execute("INSERT INTO pressure_trains VALUES(?,?,?,?,?,?,'issued')",
                               (owner.id, digest, stamp, boot, prior_run, os.getpid()))
        elif (motion or envelope or not 2 <= ordinal <= 10 or owner.conn.execute(
                """UPDATE pressure_trains SET token=?, state='issued'
                WHERE session=? AND stamp=? AND mcu_boot=? AND prior_run=? AND owner_pid=? AND state=?""",
                (digest, owner.id, stamp, boot, prior_run, os.getpid(), f"verified:{ordinal - 1}")).rowcount != 1):
            raise ValueError("Missing verified predecessor for pressure train")
    return token


class PressureSession:
    selector = 2149
    capability = "attended_2104"
    probe_name = "pressure_session_probe"
    ready_stage = "pressure_session_ready"
    permit_env = "LABCRAFT_PRESSURE_PERMIT"
    filename = "pressure-report.json"
    token_prefix = ""

    def __init__(self, db, session, token):
        self.db, self.session = db, session
        self.digest = hil.hil_digest(self.token_prefix + token)
        self.home_port = 1 if token.startswith("home1-") else 0 if token.startswith("home0-") else None
        self.limit_port = 1 if token.startswith("limit1-") else 0 if token.startswith("limit0-") else None
        self.performance = token.startswith("perf-")
        self.qualification = self.limit_port is not None or self.home_port is not None or token.startswith(("qual-", "perf-"))
        row = db.execute("SELECT stamp,mcu_boot,prior_run,owner_pid FROM pressure_trains WHERE session=? AND token=?",
                         (session, self.digest)).fetchone()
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
        row = self.db.execute("""SELECT s.state,s.close_requested,s.boot,s.expires FROM sessions s
            JOIN pressure_trains p ON p.session=s.id WHERE s.id=? AND p.token=?
            AND p.state IN ('issued','probing','started')""", (self.session, self.digest)).fetchone()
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

    def start(self, write, frame, run, profile):
        if not run or run in (self.prior_run, self.probe_run) or profile not in ("SAFE", "FULL"):
            raise ValueError("Invalid pressure run identity or profile")
        if profile == "FULL" and self.probe_run is None:
            raise ValueError("Missing verified SAFE selector probe")
        before, after = ("issued", "probing") if profile == "SAFE" else ("probing", "started")
        with self.db:
            if not self.allowed() or self.db.execute(
                    "UPDATE pressure_trains SET state=? WHERE session=? AND token=? AND state=?",
                    (after, self.session, self.digest, before)).rowcount != 1:
                raise ValueError("Pressure request already used or closed")
            if self.selector == 2149:
                self.db.execute("""CREATE TABLE IF NOT EXISTS pressure_run_ids(
                    session TEXT NOT NULL, run INTEGER NOT NULL, PRIMARY KEY(session, run))""")
                if not self.db.execute("INSERT OR IGNORE INTO pressure_run_ids VALUES(?,?)",
                                       (self.session, run)).rowcount:
                    raise ValueError("Pressure run ID was already consumed")
        # Commit consumption before sending, including when write outcome is uncertain.
        if not self.guarded_write(write, frame):
            raise ValueError("Pressure session revoked or expired before START")
        if profile == "FULL":
            self.full_run = run

    def witnesses(self, rows):
        raw = {"results": rows}
        contract.pilot_live_stamp(raw, self.stamp)
        if contract.safe_boot_count(raw) != self.boot or rows[0]["metrics"].get(self.capability) != 1:
            raise ValueError("Changed MCU boot or unsupported attended selector")
        if self.selector == 2149 and rows[0]["metrics"].get("trace_2104") != 1:
            raise ValueError("The candidate lacks attended pressure trace export")
        if self.selector == 2149:
            build = rows[0]["metrics"]
            if self.limit_port is not None:
                if (build.get("limit_2104") != 1 or type(build.get("l_port")) is not int
                        or build["l_port"] != self.limit_port or {"timer_2104", "home_2104", "h_port"} & build.keys()):
                    raise ValueError("Wrong staged limit profile or channel")
            elif "limit_2104" in build or "l_port" in build:
                raise ValueError("Unapproved staged limit capability")
            elif self.home_port is not None:
                if (build.get("home_2104") != 1 or "timer_2104" in build
                        or type(build.get("h_port")) is not int or build["h_port"] != self.home_port):
                    raise ValueError("Wrong reduced home profile or channel")
            elif "home_2104" in build or "h_port" in build or build.get("timer_2104") != 1:
                raise ValueError("The candidate lacks verified valve timer evidence")
        if self.qualification and rows[0]["metrics"].get("pr_qual") != 1:
            raise ValueError("Missing live Pressure qualification capability")

    def accept_probe(self, raw):
        if self.performance:
            pressure_cadence_report.validate_attended_handshake(raw)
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


class ServiceMotionSession(MotionSession):
    selector = 2019
    capability = "service_2019"
    probe_name = "service_motion_probe"
    token_prefix = "2019:"
    ready_stage = "service_motion_ready"

    def __init__(self, db, session, token):
        super().__init__(db, session, token)
        self.stopped = False
        self.gate_requested = False
        self.clearance = None

    def progress(self, write, run, stage, rows):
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


def collect(session, directory, scope_type=PressureSession):
    uri = (hil.hil_control_root() / "sessions.sqlite").as_uri() + "?mode=rw"
    with closing(sqlite3.connect(uri, uri=True, timeout=0.25)) as db:
        scope = scope_type(db, session, os.environ.pop(scope_type.permit_env))
        for profile, filename in (("SAFE", "probe.json"), ("FULL", scope.filename)):
            if scope.performance:
                time.sleep(contract.PERF_DRAIN_S)
                if not scope.allowed():
                    raise ValueError("Pressure permit expired during log export")
            path = directory / filename
            args = uart.build_parser().parse_args([
                "--profile", profile, "--port", contract.LC001_UART, "--fast-fail-on-missing-hello",
                "--checkpoint-reset", "--timeout-ms", "600000" if scope.selector == 2019 else "160000", "--out", str(path),
                *(["--skip-goodbye"] if profile == "SAFE" and not scope.performance else []),
            ])
            result = uart.run(args, attended_pressure=scope)
            if result:
                return result
            if profile == "SAFE":
                scope.accept_probe(json.loads(path.read_bytes()))
            elif scope.selector == 2149:
                artifact = pressure_cadence_report.decode_export(json.loads(path.read_bytes()))
                (directory / pressure_cadence_report.TRACE_FILE).write_bytes(pressure_cadence_report.trace_bytes(artifact))
        return 0 if scope.confirmed else 3


if __name__ == "__main__":
    scope_type = {(): PressureSession, ("motion-2002",): MotionSession,
                  ("motion-2019",): ServiceMotionSession}[tuple(sys.argv[3:])]
    sys.exit(collect(sys.argv[1], Path(sys.argv[2]), scope_type))
