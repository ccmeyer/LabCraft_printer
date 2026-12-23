"""Shared Pi owner for monitored qualification sessions. No standalone reset entrypoint."""
import base64
import hashlib
from contextlib import closing, contextmanager
import json
import os
from pathlib import Path
import secrets
import sqlite3
import subprocess
import threading
import time
from uuid import uuid4

from tools import hil_debug_adapter as debug, hil_pilot_contract as contract, pi_hil_session as hil, pressure_performance_log as performance
from .. import production_service as service
from . import batch, inhibited_evidence as proof
from .batch import digest, locked, require


class CleanupUnverified(RuntimeError):
    """Do not reset or restore across an unresolved owner process."""


@contextmanager
def observe(folder, python, clock, session, *, app=False, dry=False, water=False):
    """Use the same read-only, exclusive reader and wire format as a standalone run."""
    log = folder / "pressure-performance.log"
    errors = folder / "debug-reader.stderr"
    started = clock()
    # Count every received byte, including diagnostics and unterminated lines.
    header = debug.probe_debug_adapter(python)
    program = debug.BENCH_ADAPTER + r"""
import sys
if f'CP2102 {node} {device}' != sys.argv[2]:
    raise RuntimeError('CP2102 changed before reader open')
bound_input = True
""" + performance.READER
    with log.open("xb") as output, errors.open("xb") as diag:
        lifetime = (proof.WATER_OBSERVER_S if water else contract.D12_OBSERVER_S if dry else
                    contract.APP_OBSERVER_S if app else 1000)
        proc = subprocess.Popen([*debug.observer_command(python, program), str(lifetime), header],
                                cwd=folder, stdin=subprocess.PIPE, stdout=output, stderr=diag,
                                start_new_session=True)
        try:
            while proc.poll() is None and clock() - started < 15:
                lines = log.read_bytes().splitlines()
                if lines[1:2] == [b"READY"]:
                    require(lines[0] == header.encode(), "Changed CP2102 before readiness")
                    debug.check_debug_holder(header, reader_pid=proc.pid)
                    require(proc.poll() is None and clock() - started < 15, "CP2102 readiness expired")
                    break
                time.sleep(.05)
            else:
                raise ValueError("Missing CP2102 readiness before candidate or reset")
            record = dict(id=str(uuid4()), pid=proc.pid, started=started, ready=clock(),
                          holder=dict(adapter=header, sole_reader=proc.pid))
            stopped = threading.Event()

            def monitor():
                while not stopped.wait(.05):
                    if proc.poll() is not None:
                        hil.hil_request_close(hil.hil_control_root(), session)
                        break

            watcher = threading.Thread(target=monitor, daemon=True)
            watcher.start()
            try:
                yield proc, record
            finally:
                stopped.set()
                watcher.join(timeout=2)
                if watcher.is_alive():
                    raise CleanupUnverified("CP2102 monitor still active")
        finally:
            try:
                proc.stdin.close()
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                try:
                    proc.kill()
                    proc.wait(timeout=5)
                except (OSError, subprocess.TimeoutExpired) as exc:
                    raise CleanupUnverified("CP2102 reader remains active") from exc
                raise ValueError("CP2102 reader did not close normally")
            except OSError as exc:
                raise CleanupUnverified("CP2102 reader cleanup uncertain") from exc
    require(proc.returncode == 0, "CP2102 observer failed")
    record.update(closed=clock(), log=base64.b64encode(log.read_bytes()).decode(),
                  diagnostics=base64.b64encode(errors.read_bytes()).decode())


def live(db, session, approval, boot, now, needed=0):
    state = db.execute("""SELECT s.binding,s.boot,s.state,s.close_requested,s.expires,h.contact
        FROM sessions s JOIN inhibited_contact_v1 h ON h.session=s.id WHERE s.id=?""", (session,)).fetchone()
    # An unlocked worker may read a heartbeat committed while the query ran.
    # Check its age and the work deadline at the same instant after that read.
    if callable(now):
        now = now()
    require(state and state[:4] == (approval, boot, "open", 0) and state[5] is not None and 0 <= now - state[5] < 3
            and now < state[4] - batch.RECOVERY and now + needed <= state[4] - batch.RECOVERY,
            "Lost contact, closing, expired or changed qualification session")
    return now


def remaining(bound, step):
    plan = bound["plan"]
    if plan["profile"] in ("c01-passive-v1", contract.C02_SUITE, *contract.APP_CASES):
        require(step in ("install", "item-1"), "Single suite has no reset or second service")
        return plan["items"][0]["seconds"] + (plan["install_s"] if step == "install" else 0)
    return batch.reserve(bound, step)


def initialize_work(owner):
    with owner.conn:
        owner.conn.execute("""CREATE TABLE IF NOT EXISTS inhibited_work_v1(
            session TEXT, step TEXT, request TEXT UNIQUE, token TEXT UNIQUE, parent INTEGER, worker INTEGER,
            binding TEXT, deadline REAL, state TEXT, receipt TEXT, PRIMARY KEY(session,step))""")


def issue_work(owner, binding, token, deadline):
    """Store one permission inside the caller's checked reservation transaction."""
    db = owner.conn
    claim = binding["claim"]
    require(db.in_transaction and claim["session"] == owner.id, "Unbound work reservation")
    db.execute("INSERT INTO inhibited_work_v1 VALUES(?,?,?,?,?,?,?,?,'issued',NULL)",
               (owner.id, claim["step"], claim["request"], batch.token_binding(db, token), os.getpid(), None,
                json.dumps(binding), deadline))


def reserve(owner, parent, step, prior, boot, reader, folder, *, app_context=None):
    """Separate namespace from simulations, DFU and legacy single-use app permits."""
    claim = proof.claim(parent, step, prior, boot)
    index = batch.ORDER.index(step)
    plan = parent["plan"]
    c01 = plan["profile"] == "c01-passive-v1"
    c02 = plan["profile"] == contract.C02_SUITE
    scope = plan["profile"] if plan["profile"] in contract.APP_CASES else None
    require(digest(plan) == digest(contract.qualification_plan(plan["candidate"], c01=c01, c02=c02, app_scope=scope))
            and plan["admitted"] and (not (c01 or c02 or scope) or step == "item-1")
            and parent["session"] == owner.id and owner.boot == parent["pi_boot"]
            and owner.max_attempts == 1 and owner.reserve == batch.RECOVERY and not owner.recovery_only,
            "Foreign or unsupported session")
    token = secrets.token_hex(32)
    binding = dict(suite=service.SUITE, claim=claim, image=plan["candidate"]["sha256"],
                   machine_uuid=plan["machine"], folder=str(folder), observer=reader["id"],
                   state_sha256=parent["state"], approval=parent["grant"], pi_boot=owner.boot)
    if scope:
        from .app_qualification import bind
        bind(binding, parent, prior, app_context)
    if c02:
        require(parent["baseline"] == contract.C02_PRIOR["state"], "Wrong C01 restoration")
        binding.update(suite=contract.C02_SUITE, entry=prior, plan=plan)
    db = owner.conn
    with locked(db):
        now = owner.clock()
        live(db, owner.id, parent["grant"], owner.boot, now, remaining(parent, step))
        rows = db.execute("""SELECT step,state,receipt FROM inhibited_work_v1
                         WHERE session=? ORDER BY rowid""", (owner.id,)).fetchall()
        require([(k, s) for k, s, _ in rows] == [(s, "complete") for s in batch.ORDER[:index]],
                "Spent, unresolved or out-of-order request")
        if index:
            previous = json.loads(rows[-1][2])
            require(previous["status"] == "passed" and
                    (previous if index == 1 else previous["entry"]) == prior,
                    "No verified predecessor")
        else:
            attempt, = db.execute("SELECT id,state,receipt FROM requests WHERE session=?", (owner.id,))
            install = json.loads(attempt[2])
            require(attempt[:2] == ("candidate-1", "complete") and install["status"] == "passed"
                    and install["collector_evidence"]["sha256"] == prior["sha256"],
                    "Missing candidate receipt")
        deadline = now + (plan["reset_s"] if index == 1 else plan["items"][index // 2]["seconds"])
        issue_work(owner, binding, token, deadline)
    return binding, token


class ServicePermit:
    def __init__(self, db, session, token):
        self.db, self.session = db, session
        self.key = (session, batch.token_binding(db, token), os.getppid(), os.getpid())
        with locked(db):
            row = db.execute("""UPDATE inhibited_work_v1 SET state='claimed',worker=?
                WHERE session=? AND token=? AND parent=? AND state='issued'
                AND step IN ('item-1','item-2') RETURNING binding""",
                (self.key[-1], *self.key[:-1])).fetchone()
            require(row, "Invalid or spent service permission")
            self.binding = json.loads(row[0])
            self.check()

    def check(self):
        row = self.db.execute("""SELECT deadline,binding FROM inhibited_work_v1
            WHERE session=? AND token=? AND parent=? AND worker=? AND state='claimed'""", self.key).fetchone()
        require(row and self.key[2:] == (os.getppid(), os.getpid())
                and json.loads(row[1]) == self.binding, "Worker changed, expired or revoked")
        require(self.binding["pi_boot"] == hil.hil_boot_id(), "Changed Pi boot")
        now = live(self.db, self.session, self.binding["approval"], self.binding["pi_boot"], hil.hil_clock)
        require(now < row[0], "Worker changed, expired or revoked")

    def write(self, operation):
        with locked(self.db):
            self.check()
            operation()


def app_child(session, token):
    from .. import app_mcu_session
    from .app_qualification import check_binding
    uri = (hil.hil_control_root() / "sessions.sqlite").as_uri() + "?mode=rw"
    with closing(sqlite3.connect(uri, uri=True, timeout=.25)) as db:
        permit = ServicePermit(db, session, token)
        check_binding(permit.binding, session)
        require(Path.cwd() == Path(permit.binding["folder"]), "Unexpected app directory")
        return app_mcu_session.collect(permit, session, Path.cwd())


def service_child(session, token):
    uri = (hil.hil_control_root() / "sessions.sqlite").as_uri() + "?mode=rw"
    with closing(sqlite3.connect(uri, uri=True, timeout=.25)) as db:
        permit = ServicePermit(db, session, token)
        require(Path.cwd() == Path(permit.binding["folder"]), "Unexpected service directory")
        require(permit.binding["suite"] == service.SUITE, "Wrong passive suite")
        c01 = permit.binding["image"] == contract.C01_IMAGE
        return service.collect(permit, session, Path.cwd(), inhibited_pair=not c01, c01=c01)


def spend_reset(owner, binding, token, check, reader):
    """Owner only. Commit the spend first. No GPIO grant travels to any child."""
    db = owner.conn
    claim = binding["claim"]
    require(claim["step"] == "reset-only" and 0 < claim["boot"] < 0xffffffff,
            "Wrong permission or boot counter would wrap")
    key = (owner.id, claim["request"], batch.token_binding(db, token), os.getpid(), json.dumps(binding))
    with locked(db):
        live(db, owner.id, binding["approval"], owner.boot, owner.clock())
        row = db.execute("""UPDATE inhibited_work_v1 SET state='spent',worker=parent
            WHERE session=? AND request=? AND token=? AND parent=? AND binding=?
            AND step='reset-only' AND state='issued' RETURNING deadline""", key).fetchone()
        require(row and owner.clock() < row[0], "Invalid or consumed application reset")
    check()
    with locked(db):
        require(db.execute("""SELECT 1 FROM inhibited_work_v1 WHERE session=? AND request=?
            AND token=? AND parent=? AND binding=? AND state='spent'""", key).fetchone(),
            "Reset worker changed")
        def guard():
            now = owner.clock()
            live(db, owner.id, binding["approval"], hil.hil_boot_id(), now)
            require(now + 1 < row[0] and reader.poll() is None, "Reset expired or observer lost")
        guard()
        # Caller holds the machine lock AND the spent-claim transaction. The
        # standalone reset and download guards remain unchanged and disjoint.
        require(hil.hil_is_printer_host() and "LABCRAFT_DFU_PERMIT" not in os.environ,
                "Application reset cannot use DFU authority")
        journal = Path(db.execute("PRAGMA database_list").fetchone()[2]).resolve()
        require(binding["pi_boot"] == owner.boot and journal == hil.hil_control_root() / "sessions.sqlite",
                "Foreign reset journal")
        import dfu_update
        require(not dfu_update._rom_devices(), "Unexpected ROM device before application reset")
        guard()
        with dfu_update.BootReset(boot_chip="gpiochip0", boot_offset=24, rst_chip="gpiochip0",
                                  rst_offset=23, boot_active_high=True, reset_active_low=False) as pins:
            pins.set_boot_enabled(False)
            time.sleep(.02)
            guard()
            pins.pulse_reset(low_ms=200)


def seal(owner, binding, status):
    with locked(owner.conn):
        now = owner.clock()
        live(owner.conn, owner.id, binding["approval"], owner.boot, now)
        step = binding["claim"]["step"]
        previous = "spent" if step == "reset-only" else "claimed"
        row = owner.conn.execute("""UPDATE inhibited_work_v1 SET state='complete',receipt=?
            WHERE session=? AND step=? AND state=? AND parent=? AND binding=? AND deadline>?""",
            (json.dumps(status, allow_nan=False), owner.id, step, previous, os.getpid(), json.dumps(binding), now))
        require(row.rowcount == 1, "Cannot seal unclaimed, expired or repeated request")


def safe_bytes(stage):
    path = Path(stage["collector_evidence"]["path"])
    require(stage["status"] == "passed" and not stage.get("cleanup_unverified")
            and not path.with_name(path.name + ".reset.json").exists(), "Failed SAFE or uncertain cleanup")
    return dict(raw=base64.b64encode(path.read_bytes()).decode(), sha256=stage["collector_evidence"]["sha256"])


def exercise(owner, request, folder, result, *, released, install, continuity, collect, run_child, save, app_context=None):
    """Wrap the existing one-candidate dispatch. Its owner still owes exactly one close."""
    contract.check_inhibited_request(request)
    pair = request[contract.monitored_scope(request)]
    app = contract.monitored_scope(request) in contract.APP_CASES
    powered = "c02" in request
    plan = pair["plan"]
    require(len(result["items"]) == len(plan["items"]), "Different qualification item count")
    # Capture the already verified released state and SAFE report before the
    # first transition replaces the state file. No extra device interaction.
    evidence = dict(state=base64.b64encode(released.path.read_bytes()).decode(),
                    safe=base64.b64encode(Path(released.payload["safe_evidence_path"]).read_bytes()).decode())
    baseline = proof.verify_baseline(evidence, pair["released_state"])
    result["baseline_evidence"] = evidence
    grant = digest(contract.candidate_grant(request, 1))
    require(app or powered or all(item["case"] == service.SUITE and item["checks"] == list(service.CASES) for item in plan["items"]),
            "Passive service changed")
    initialize_work(owner)
    prior = None
    for index, item in enumerate(result["items"], 1):
        step = f"item-{index}"
        owner.attendance_phase = step
        target = folder / step
        target.mkdir(exist_ok=False)
        needed = remaining(pair, "install" if index == 1 else "reset-only")
        live(owner.conn, owner.id, grant, owner.boot, owner.clock(), needed)
        continuity(index == 1)
        with observe(target, request["shared_python"], owner.clock, owner.id, app=app,
                     dry=plan["profile"] == "d12") as (proc, reader):
            def check(before=False, seconds=0):
                state = continuity(before)
                live(owner.conn, owner.id, grant, owner.boot, owner.clock(), seconds)
                require(proc.poll() is None, "CP2102 reader exited")
                return state
            item.update(observer=reader, started=owner.clock())
            check(index == 1, needed)
            if index == 1:
                stage = install()
                state = check()
                proof.verify_installation_option(stage, owner.id, owner.boot)
                identity = stage["rom_identity"]
                require(identity["usb_path"] == plan["usb"] and identity["policy"] == plan["bench"]
                        and identity["predecessor_sha256"] == plan["release"][1], "Wrong installed target")
                parent = result["parent"] = dict(session=owner.id, grant=grant, plan=plan, pi_boot=owner.boot,
                    baseline=pair["released_state"], operator=request["operator"], state=state, target=identity,
                    workflow=request["workflow_config_canonical_sha256"])
                if app:
                    parent["app_context_sha256"] = digest(app_context)
            else:
                owner.attendance_phase = "reset-only"
                require(reader["id"] != prior["observer"]
                        and (target / "pressure-performance.log").read_bytes().splitlines()[0].decode() == prior["reader"],
                        "Changed observer device or repeated reader")
                reset, token = reserve(owner, parent, "reset-only", prior, prior["boot"], reader, target)
                result["reset"] = dict(claim=reset["claim"], status="uncertain")
                save()
                spend_reset(owner, reset, token, check, proc)
                check(seconds=340 + plan["items"][1]["seconds"])
                stage = collect("inhibited-restart")
            item["entry"] = safe_bytes(stage)
            start = proof.verify_entry(item, plan, baseline, prior)
            if prior:
                check()
                transition = dict(claim=reset["claim"], entry=start, status="passed")
                seal(owner, reset, transition)
                result["reset"] = transition
            else:
                result["prior_run_id"] = start["run"]
            owner.attendance_phase = step
            require(check(seconds=remaining(parent, step)) == parent["state"], "Installation changed")
            binding, token = reserve(owner, parent, step, start, start["boot"], reader, target,
                                     app_context=app_context)
            item["status"] = "failed"
            run_child(target, token)
            if powered:
                from .c02 import capture
                capture(owner, target, item, binding)
            elif app:
                from .app_qualification import capture
                capture(target, item, binding)
            else:
                raw = (target / "production-service.json").read_bytes()
                report = json.loads(raw)
                require(report["binding"] == binding and report["status"] == "passed"
                        and report["host_checks"] == service.analyze(report["cases"]), "Passive collector failed")
                item.update(service=base64.b64encode(raw).decode(), service_sha256=hashlib.sha256(raw).hexdigest())
            if not powered:
                check(seconds=340)
                owner.attendance_phase = step + "-witness"
                item["witness"] = safe_bytes(collect("inhibited-" + step + "-witness"))
            begin = owner.clock()
            time.sleep(contract.PERF_DRAIN_S)
            item["drain_s"] = owner.clock() - begin
            check()
        continuity(False)
        try:
            verified = proof.verify_item(parent, item, index, start)
        except performance.RejectedSamples as exc:
            # The decoder consumed the complete stream. Keep the failed
            # observations, but never seal a receipt or advance the session.
            item["rejected_samples"] = exc.evidence
            raise
        if prior:
            require(not set(prior["runs"]).intersection(verified["runs"]), "Service run reused across boots")
        seal(owner, binding, verified)
        item.update(status=verified["status"], receipt_sha256=digest(verified), review=verified["review"])
        save()
        require(item["status"] == "passed", "Pressure timing review required")
        prior = verified
    result.update(status="passed", flash_count=0)
