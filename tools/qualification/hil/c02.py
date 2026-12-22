"""One monitored, attended C02. Reuse the 2149 wire collector with an exclusive permit."""
import base64
import hashlib
import json
from pathlib import Path
import sqlite3

from tools import attended_pressure, hil_pilot_contract as contract, pressure_performance_log as perf
from tools import pressure_cadence_report as cadence
from . import inhibited, inhibited_evidence as proof, qualification
from .batch import digest, locked, require


def verify_predecessor(db, session, boot):
    """Under the owner lock, require the reviewed C01 as the last closed session."""
    require(contract.c02_image_ready(), "No reviewed C01 predecessor for this powered image")
    prior = contract.C02_PRIOR
    row = db.execute("""SELECT id,binding,boot,state,close_requested,report FROM sessions
                      WHERE id<>? ORDER BY rowid DESC LIMIT 1""", (session,)).fetchone()
    require(row and row[:5] == (prior["session"], prior["grant"], boot, "closed", 0),
            "Missing immediate verified C01 on this Pi boot")
    report = json.loads(row[5])
    require(digest(report) == prior["report"], "Changed C01 journal report")
    service = report["production_service"]
    parent = service["parent"]
    require(digest(service) == prior["service"] and parent["session"] == prior["session"]
            and parent["grant"] == prior["grant"] and parent["pi_boot"] == boot
            and parent["plan"]["candidate"] == dict(commit=prior["commit"], sha256=contract.C01_IMAGE,
                                                    build_stamp=contract.C01_STAMP)
            and report["status"] == service["status"] == "passed" and report["attendance"]["status"] == "live"
            and report["postflight"]["processes"] == [], "Changed or failed C01 evidence")
    contract.verify_peak_restoration(report, contract.INHIBITED_RELEASE, prior["state"])
    proof.verify_installation_option(report["stages"][0], prior["session"], boot)
    proof.verify_single_close(report, prior["state"], c02=False, predecessor=True)


class Session(attended_pressure.PressureSession):
    """One child, two durable START reservations, no general pressure permit."""
    permit_env = "LABCRAFT_C02_PERMIT"
    performance = True

    def __init__(self, db, session, token):
        self.db, self.session = db, session
        self.permit = inhibited.ServicePermit(db, session, token)
        binding = self.permit.binding
        require(binding["suite"] == contract.C02_SUITE and binding["claim"]["step"] == "item-1"
                and binding["claim"]["session"] == session and binding["image"] == contract.C01_IMAGE
                and Path(binding["folder"]) == Path.cwd(), "Wrong C02 child or working directory")
        plan = binding["plan"]
        require(plan["admitted"] and digest(plan) == digest(contract.c02_preview(plan["candidate"])),
                "C02 plan or pin changed")
        self.entry = binding["entry"]
        self.stamp = contract.C01_STAMP
        self.prior_run = self.entry["run"]
        self.probe = self.probe_run = self.full_run = None
        self.confirmed = False
        with locked(db):
            self.permit.check()
            db.execute("""CREATE TABLE IF NOT EXISTS c02_starts_v1(
                session TEXT, profile TEXT, run INTEGER, confirmation TEXT,
                PRIMARY KEY(session, profile), UNIQUE(session, run))""")

    def allowed(self):
        try:
            self.permit.check()
            return True
        except (ValueError, sqlite3.Error):
            return False

    def guarded_write(self, write, frame):
        with locked(self.db):
            if not self.allowed():
                return False
            if write(frame) != len(frame):
                raise OSError("Incomplete C02 UART write")
        return True

    def start(self, write, frame, run, profile):
        require(type(run) is int and 0 < run < 2**32 and run not in (self.prior_run, self.probe_run)
                and profile in ("SAFE", "FULL"), "Invalid C02 run or profile")
        with locked(self.db):
            self.permit.check()
            prior = starts(self.db, self.session)
            if profile == "SAFE":
                require(not prior, "C02 probe already attempted")
            else:
                require(self.probe and prior == [("SAFE", self.probe_run, None)], "Missing or spent C02 probe")
                qualification.check_pressure(self.probe, self.entry, self.probe_run, probe=True, stamp=self.stamp)
            self.db.execute("INSERT INTO c02_starts_v1 VALUES(?,?,?,NULL)", (self.session, profile, run))
        # A lost write acknowledgement must never create a second attempt.
        require(self.guarded_write(write, frame), "C02 revoked before START")
        if profile == "FULL":
            self.full_run = run

    def accept_probe(self, raw):
        require(starts(self.db, self.session) == [("SAFE", raw["run_id"], None)], "Uncorrelated C02 probe")
        qualification.check_pressure(raw, self.entry, raw["run_id"], probe=True, stamp=self.stamp)
        self.probe_run, self.probe = raw["run_id"], raw

    def witnesses(self, rows):
        # Called by PressureSession.progress before its first RESUME.
        qualification.pressure_witnesses(rows, self.entry, self.stamp)
        with locked(self.db):
            self.permit.check()
            seal = digest([self.entry, self.probe, self.full_run, "one 2149 FULL"])
            changed = self.db.execute("""UPDATE c02_starts_v1 SET confirmation=? WHERE session=?
                AND profile='FULL' AND run=? AND confirmation IS NULL""", (seal, self.session, self.full_run))
            require(changed.rowcount == 1, "Unexpected C02 confirmation")


def starts(db, session):
    return db.execute("SELECT profile,run,confirmation FROM c02_starts_v1 WHERE session=? ORDER BY rowid",
                      (session,)).fetchall()


def collect(session):
    return attended_pressure.collect(session, Path.cwd(), Session)


def capture(owner, target, item, binding):
    probe = json.loads((target / "probe.json").read_bytes())
    train = json.loads((target / Session.filename).read_bytes())
    rows = starts(owner.conn, owner.id)
    require(len(rows) == 2 and rows[0] == ("SAFE", probe["run_id"], None)
            and rows[1][:2] == ("FULL", train["run_id"]) and rows[1][2], "Incomplete C02 wire receipts")
    trace = (target / cadence.TRACE_FILE).read_bytes()
    record = dict(binding=binding, probe=probe, train=train, confirmed=rows[1][2],
                  trace_sha256=hashlib.sha256(trace).hexdigest())
    raw = json.dumps(record, sort_keys=True, allow_nan=False).encode()
    item.update(pressure=base64.b64encode(raw).decode(), pressure_sha256=hashlib.sha256(raw).hexdigest())


def verify_item(parent, item, expected, start):
    work = proof.unseal(item["pressure"], item["pressure_sha256"])
    require(set(work) == {"binding", "probe", "train", "confirmed", "trace_sha256"},
            "Unexpected C02 workload")
    bound = work["binding"]
    plan = parent["plan"]
    require(plan["prior"] == contract.C02_PRIOR and parent["baseline"] == contract.C02_PRIOR["state"]
            and bound["suite"] == contract.C02_SUITE and digest(bound["plan"]) == digest(plan)
            and digest(bound["entry"]) == digest(start) and digest(bound["claim"]) == digest(expected)
            and bound["approval"] == parent["grant"] and bound["observer"] == item["observer"]["id"]
            and bound["image"] == contract.C01_IMAGE and bound["state_sha256"] == parent["state"]
            and bound["pi_boot"] == parent["pi_boot"] and bound["machine_uuid"] == plan["machine"]
            and item["drain_s"] >= contract.PERF_DRAIN_S and not {"witness", "service"}.intersection(item),
            "Unbound C02 session or missing reader drain")
    runs = [start["run"], work["probe"]["run_id"], work["train"]["run_id"]]
    require(len(set(runs)) == 3 and all(type(r) is int and 0 < r < 2**32 for r in runs), "Reused C02 run")
    details = qualification.check_open_air(work, start, runs, stamp=contract.C01_STAMP)
    require(work["trace_sha256"] == details["trace_sha256"], "Changed C02 trace export")
    observer, data = proof.verify_observer(item, profile=plan["profile"])
    reader = dict(drain_ms=item["drain_s"] * 1000, elapsed_ms=(observer["closed"] - observer["ready"]) * 1000)

    def check_train(capture):
        result = qualification.check_capture(capture, runs, start, reader, details, work, True)
        require(result["starts"] == [10, 10] and result["generations"] == 3, "Unexpected C02 activity")
        result["recorder"] = proof.recorder_costs(capture, data, item["drain_s"])
        return result

    try:
        capture = proof.verify_recorder(plan, data, runs, boot=start["boot"])
    except perf.RejectedSamples as exc:
        # The raw decoder stays strict. Only the matched C02 trace can
        # distinguish a single vent rebound from a dispensing failure.
        result = check_train(dict(sessions=exc.summaries, sha256=exc.evidence["sha256"]))
        if "vent_spike" not in result["details"]:
            exc.evidence.update(recorder=result["recorder"], review=result["review"],
                                trace_sha256=details["trace_sha256"])
            raise
    else:
        result = check_train(capture)
    require("rejected_samples" not in item, "Contradictory C02 rejection evidence")
    # FULL's 1041 has just been matched to the same boot and retained history.
    result.update(claim=expected, witness=dict(boot=start["boot"], history=start["history"]),
                  reader=data.splitlines()[0].decode(), observer=observer["id"], pressure=item["pressure_sha256"],
                  capture=digest([observer, item["started"], item["drain_s"]]),
                  status="review" if result["review"] else "passed")
    return result
