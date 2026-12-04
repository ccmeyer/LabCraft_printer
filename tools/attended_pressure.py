"""Single-use Pi collector for the attended LC-001 open-air 2104 fixture."""

from contextlib import closing
import json
import os
from pathlib import Path
import secrets
import sqlite3
import sys

if __package__:
    from . import hil_pilot_contract as contract, pi_hil_session as hil, run_selftest as uart
else:
    import hil_pilot_contract as contract
    import pi_hil_session as hil
    import run_selftest as uart


def issue(owner, stamp, boot, prior_run):
    token = os.urandom(32).hex()
    with owner.conn:
        owner.conn.execute("""CREATE TABLE IF NOT EXISTS pressure_trains(
            session TEXT PRIMARY KEY, token TEXT UNIQUE NOT NULL, stamp TEXT NOT NULL,
            mcu_boot INTEGER NOT NULL, prior_run INTEGER NOT NULL, owner_pid INTEGER NOT NULL, state TEXT NOT NULL)""")
        owner.conn.execute("INSERT INTO pressure_trains VALUES(?,?,?,?,?,?,'issued')",
                           (owner.id, hil.hil_digest(token), stamp, boot, prior_run, os.getpid()))
    return token


class PressureSession:
    def __init__(self, db, session, token):
        self.db, self.session = db, session
        row = db.execute("SELECT stamp,mcu_boot,prior_run,owner_pid FROM pressure_trains WHERE session=? AND token=?",
                         (session, hil.hil_digest(token))).fetchone()
        if row is None:
            raise ValueError("Missing owner permit for attended 2104")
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

    def start(self, write, frame, run, profile):
        if not run or run in (self.prior_run, self.probe_run) or profile not in ("SAFE", "FULL"):
            raise ValueError("Invalid pressure run identity or profile")
        if profile == "FULL" and self.probe_run is None:
            raise ValueError("Missing verified SAFE selector probe")
        before, after = ("issued", "probing") if profile == "SAFE" else ("probing", "started")
        with self.db:
            if not self.allowed() or self.db.execute(
                    "UPDATE pressure_trains SET state=? WHERE session=? AND state=?",
                    (after, self.session, before)).rowcount != 1:
                raise ValueError("Pressure request already used or closed")
        # Commit consumption before sending, including when write outcome is uncertain.
        if not self.guarded_write(write, frame):
            raise ValueError("Pressure session revoked or expired before START")
        if profile == "FULL":
            self.full_run = run

    def witnesses(self, rows):
        raw = {"results": rows}
        contract.pilot_live_stamp(raw, self.stamp)
        if contract.safe_boot_count(raw) != self.boot or rows[0]["metrics"].get("attended_2104") != 1:
            raise ValueError("Changed MCU boot or unsupported pressure session")

    def accept_probe(self, raw):
        rows = raw["results"]
        if (raw["profile"] != "SAFE" or raw["aborted"] is not False or raw.get("reset_report")
                or raw.get("startup_reset_report") or raw["summary"] != dict(total=3, passed=3, failed=0)
                or [r["test_id"] for r in rows] != [1006, 1041, 2149] or not all(r["pass"] is True for r in rows)
                or rows[-1]["name"] != "pressure_session_probe" or rows[-1]["metrics"] != dict(selector=2149, actuated=0)):
            raise ValueError("Missing non-actuating 2104 capability probe")
        self.witnesses(rows)
        self.probe_run = raw["run_id"]

    def progress(self, write, run, stage, rows):
        if run != self.full_run:
            raise ValueError("Pressure progress belongs to another run")
        if not self.confirmed:
            if stage != "pressure_session_ready":
                return True
            if [row["test_id"] for row in rows] != [1006, 1041]:
                raise ValueError("Unexpected 2104 admission inventory")
            self.witnesses(rows)
            self.confirmed = True
        return self.guarded_write(write, uart.build_control(uart.CMD_RESUME, 0x7C, run))


def collect(session, directory):
    uri = (hil.hil_control_root() / "sessions.sqlite").as_uri() + "?mode=rw"
    with closing(sqlite3.connect(uri, uri=True, timeout=0.25)) as db:
        scope = PressureSession(db, session, os.environ.pop("LABCRAFT_PRESSURE_PERMIT"))
        for profile, filename in (("SAFE", "probe.json"), ("FULL", "pressure-report.json")):
            path = directory / filename
            args = uart.build_parser().parse_args([
                "--profile", profile, "--port", contract.LC001_UART, "--fast-fail-on-missing-hello",
                "--checkpoint-reset", "--timeout-ms", "160000", "--out", str(path),
                *(["--skip-goodbye"] if profile == "SAFE" else []),
            ])
            result = uart.run(args, attended_pressure=scope)
            if result:
                return result
            if profile == "SAFE":
                scope.accept_probe(json.loads(path.read_bytes()))
        return 0 if scope.confirmed else 3


if __name__ == "__main__":
    sys.exit(collect(sys.argv[1], Path(sys.argv[2])))
