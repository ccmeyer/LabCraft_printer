"""Water adapter for the monitored Pi owner. No CLI, grant, pin or default device factories.

Admission belongs to the pinned outer pilot,
never to an item, a simulated session or a successful replay.
"""
import base64
from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass
import json
import multiprocessing
import os
from pathlib import Path
import secrets
import sqlite3
import subprocess
import time

from tools import firmware_state, hil_pilot_contract as contract
from . import batch, d04_attended, d04_confirmations, d04_inspection, d04_qualification as water
from . import d04_session, exit_evidence, inhibited, inhibited_evidence as proof
from .batch import digest, locked, require

SUITE = "monitored-water-v1"


def authority(request):
    # No implicit fall-through from the earlier C/D grants or preview.
    contract.check_inhibited_request(request)
    water.check_recipe()
    require(contract.monitored_scope(request) == "d04" and request["d04"]["plan"]["admitted"] is True,
            "D04 is closed")


def check_release(owner, plan):
    # The plan names the tag. The Pi journals its resolved commit for recovery.
    # authority() checks both request fields against these pins before dispatch.
    require(plan["release"] == batch.RELEASE == ["v1.3.1", contract.INHIBITED_RELEASE]
            and owner.release == [contract.INHIBITED_TAG_COMMIT, contract.INHIBITED_RELEASE],
            "Wrong Water release tag, recovery commit or artifact")


def approved(owner, request):
    authority(request)
    key = digest(contract.candidate_grant(request, 1))
    plan = request["d04"]["plan"]
    candidate, = request["pilot_candidates"]
    check_release(owner, plan)
    require(owner.id == request["windows_transaction_id"] and owner.inhibited_grant == key
            and owner.max_attempts == 1 and not owner.recovery_only and not owner.previous_sessions
            and owner.reserve == batch.RECOVERY
            and owner.candidates == [[candidate["commit"], candidate["sha256"]]]
            and candidate == plan["candidate"] and plan["profile"] == "d04"
            and plan["app_source"] == water.APP_SOURCE and plan["prior"] == water.PRIOR
            and request["d04"]["released_state"] == water.PRIOR["state"]
            and (candidate["sha256"], candidate["build_stamp"]) == exit_evidence.BUILD
            and request["operator"].strip() and request["operator"].casefold() != "simulated",
            "Wrong Water owner, predecessor, image or operator")
    return key


def installed(request, expected):
    """Verify the current transaction, not just a compatible firmware role."""
    candidate, = request["pilot_candidates"]
    state = firmware_state.load_state(Path(request["firmware_state_path"]))
    require(state.sha256 == expected and state.role == "development"
            and state.payload["flash_transaction_id"] == request["windows_transaction_id"],
            "Water firmware state changed")
    firmware_state.require_hardware_compatible(
        state, machine_id="LC-001", development_commit=candidate["commit"],
        development_artifact_sha256=candidate["sha256"], released_artifact_sha256=contract.INHIBITED_RELEASE)
    return state


@dataclass(frozen=True)
class Installation:
    """Checked by the development bootstrap, on open and before every transmission."""
    request: dict
    state: str
    context: dict
    approval: str

    def check(self, app):
        require(digest(contract.candidate_grant(self.request, 1)) == self.approval
                and app.geometry.machine_uuid == self.request["machine_uuid"] == contract.LC001_MACHINE_UUID
                and app.commit == self.request["expected_commit"]
                and self.context == dict(data_root=str(app.store.root), store_id=app.store.store_id,
                    machine_id="LC-001", state_path=self.request["firmware_state_path"]),
                "Changed Water installation or development store")
        installed(self.request, self.state)

    def checkout(self, repo):
        authority(self.request)
        require(repo == Path(self.request["development_repo"]) == Path(contract.PRINT_CHECKOUT)
                and subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=repo, text=True).strip()
                    == self.request["expected_commit"]
                and not subprocess.check_output(["git", "branch", "--show-current"], cwd=repo).strip()
                and not subprocess.check_output(["git", "status", "--porcelain"], cwd=repo).strip(),
                "Wrong Water development checkout")


def binding(grant, result):
    request = grant["request"]
    authority(request)
    plan = request["d04"]["plan"]
    geometry, fixture = grant["geometry"], grant["development"]
    context = grant["context"]
    approval = digest(contract.candidate_grant(request, 1))
    d04_confirmations.verify_setup(grant)
    require(grant["source"] == result["source"] == SUITE and result["binding"] == digest(grant)
            and result["session"] == grant["session"] == request["windows_transaction_id"]
            and grant["operator"] == grant["reviewer"] == request["operator"]
            and grant["plan"] == plan and grant["stop_review"] is True
            and fixture["machine"] == geometry["machine_uuid"] == request["machine_uuid"]
            and fixture["commit"] == plan["candidate"]["commit"]
            and fixture["geometry"] == digest(geometry) and fixture["store"] == context["store_id"]
            == geometry["store_id"] and result["boot"] == result["entry"]["boot"],
            "Wrong monitored Water worker")
    claim = proof.claim(grant, "item-1", result["entry"], result["boot"])
    return dict(suite=SUITE, claim=claim, plan=plan, approval=approval, pi_boot=grant["pi_boot"],
                machine_uuid=fixture["machine"], store=fixture["store"], geometry=digest(geometry),
                observer=grant["observer"], operator=grant["operator"], state=grant["state"],
                installation=grant["installation"], folder=grant["folder"])


def check_child(worker, app, grant):
    b = worker.permit.binding
    install = app.installation
    require(type(install) is Installation and install.approval == b["approval"] and install.state == b["state"]
            and digest(install.request) == digest(grant["request"]) and install.context == grant["context"]
            and str(app.folder) == b["folder"]
            and b["pi_boot"] == inhibited.hil.hil_boot_id(), "Wrong monitored Water runtime")
    app.check()


@dataclass(frozen=True)
class PilotBench:
    """Dependencies supplied by the outer pilot, never by the request or the child."""
    image: bytes
    released: object
    context: dict
    status: dict
    reviewer: object
    continuity: Callable
    install: Callable
    collect: Callable
    port_idle: Callable
    worker_entry: Callable


def prepare_worker(owner, request, status, context, target, state, reviewer, port_idle, worker_entry):
    """Spawn only the launcher's worker. It has no work permit until the owner claims the rack."""
    from . import d04_channel
    installation = Installation(request, state, context, approved(owner, request))
    require(reviewer.reviewer == request["operator"] and port_idle() is True, "Wrong reviewer or busy UART")
    ctx = multiprocessing.get_context("spawn")
    parent, worker = ctx.Pipe()
    process = ctx.Process(target=worker_entry, args=(worker, status, target, installation))
    supervisor = d04_channel.Supervisor(process, parent, reviewer, port_idle=port_idle)
    try:
        process.start()
        worker.close()
        return supervisor, d04_channel.receive(parent, "ready", timeout=60)
    except BaseException:
        worker.close()
        retire_worker(supervisor)
        raise


def retire_worker(supervisor):
    """Never infer clearance from retiring a process or closing its pipe."""
    supervisor.pipe.close()
    process = supervisor.process
    if process.pid is not None:
        process.join(5)
        if process.is_alive():
            process.terminate()
            process.join(5)
        if process.is_alive():
            raise inhibited.CleanupUnverified("Water worker still active")
    process.close()


def child(pipe, status, folder, installation, *, serial_factory, history):
    """Run in the owned Qt worker. The operator screen and CP2102 stay with the parent."""
    from PySide6.QtWidgets import QApplication
    from . import array_observer, d04_channel, d04_development, d04_fixture, d04_feedback

    qt = QApplication.instance() or QApplication([])
    with d04_development.bootstrap(status, folder, serial_factory=serial_factory, installation=installation) as app:
        # Stage the nominal Water assignment in the fresh experiment. The
        # separate fixture question must be answered before the sole UART open.
        head = d04_fixture.build(app)
        app.model.rack_model.confirm_slot(0)
        head.set_absolute_volume(d04_fixture.LOAD_UL)
        trace = array_observer.Observer()
        store, stream = history
        history_dir = Path(store.root_dir).resolve(strict=True)
        require(store is not app.model.calibration_memory_store
                and history_dir.parent == folder.parent / "history", "Use an isolated D05 history store")
        peer = d04_feedback.WaterRun(app, trace, array_observer.HistoryProbe(qt, store, stream, trace))
        d04_channel.send(pipe, "ready", dict(identity=app.identity(), geometry=app.geometry))
        claim = d04_channel.receive(pipe, "claim")
        grant, result = claim["grant"], claim["result"]
        journal = inhibited.hil.hil_control_root() / "sessions.sqlite"
        require(claim["uri"] == journal.as_uri() + "?mode=rw"
                and grant["source"] == SUITE and grant["state"] == installation.state
                and digest(grant["request"]) == digest(installation.request), "Wrong D04 application claim")
        with closing(sqlite3.connect(claim["uri"], uri=True, timeout=.25)) as db:
            worker = d04_attended.Worker(db, grant, result, claim["token"], peer.capture, app.check)
            recording = d04_channel.run_water(pipe, worker, peer, grant, result,
                lambda prompt, service: d04_channel.ask(pipe, prompt, service=service))
            if recording is not None:
                # Derive chunk counts from actual bytes during owner replay.
                d04_channel.complete(pipe, worker, result, recording, None)


def _reserve(owner, grant, result):
    b = binding(grant, result)
    token = secrets.token_hex(32)
    db = owner.conn
    with locked(db):
        now = owner.clock()
        work = grant["plan"]["items"][0]["seconds"]
        inhibited.live(db, owner.id, b["approval"], owner.boot, now, work)
        require(owner.boot == b["pi_boot"] and approved(owner, grant["request"]) == b["approval"]
                and not db.execute("SELECT 1 FROM inhibited_work_v1 WHERE session=?", (owner.id,)).fetchone(),
                "Wrong boot or spent D04 permission")
        check_candidate(owner, b)
        d04_attended.hold(owner, b, token, now + work)
    return b, token


def check_candidate(owner, b):
    row, = owner.conn.execute("SELECT id,kind,binding,state,receipt FROM requests WHERE session=?", (owner.id,))
    require(row[:4] == ("candidate-1", "candidate", digest(owner.candidates[0]), "complete")
            and digest(json.loads(row[4])) == b["installation"], "Changed Water candidate receipt")
    stage = json.loads(row[4])
    proof.verify_installation_option(stage, owner.id, owner.boot)
    target = stage["rom_identity"]
    permits = owner.conn.execute("""SELECT p.request,p.used,p.sha,p.serial,p.usb_path,r.expected,r.observed,
        r.refusal,r.devnum,w.evidence FROM dfu_permits p LEFT JOIN lc001_readbacks r
        ON (p.session,p.request)=(r.session,r.request) LEFT JOIN lc001_watchdog_v1 w
        ON (p.session,p.request)=(w.session,w.request) WHERE p.session=?""", (owner.id,)).fetchall()
    require(len(permits) == 1 and permits[0][:-1] == ("candidate-1", 1, owner.candidates[0][1],
            target["serial"], "3-1", owner.release[1], owner.release[1], None, target["devnum"])
            and json.loads(permits[0][-1]) == target["watchdog_option"], "Changed D04 download evidence")


def _release_bytes(state):
    return dict(state=base64.b64encode(state.path.read_bytes()).decode(),
                safe=base64.b64encode(Path(state.payload["safe_evidence_path"]).read_bytes()).decode())


def _clear(owner, b, supervisor, recording, result):
    """Retirement is independent of subsequent recording quality or timing review."""
    supervisor.verify_return()
    d04_session.review_application(*recording)
    require(supervisor.port_idle() is True, "Water UART still held")
    receipt = d04_attended._recording_digest(recording)
    with locked(owner.conn):
        check_candidate(owner, b)
        claim, = owner.conn.execute("""SELECT parent,worker,state,receipt,binding FROM inhibited_work_v1
            WHERE session=?""", (owner.id,))
        require(claim[:4] == (os.getpid(), supervisor.process.pid, "claimed", None)
                and digest(json.loads(claim[4])) == digest(b), "Changed Water worker")
        changed = owner.conn.execute("""UPDATE hil_rack_hold_v1 SET clearance=?
            WHERE session=? AND binding=? AND clearance IS NULL""", (receipt, owner.id, digest(b)))
        require(changed.rowcount == 1, "Unconfirmed Water return")
    result.update(retired=receipt, clearance="clear", application_run=recording[0].recipe.hello)


def load_recording(path):
    return decode_recording(path.read_bytes())


def decode_recording(raw):
    from . import d04_channel
    return d04_channel.recording(*json.loads(raw, object_hook=d04_channel._decode))


def replay(request, result, recording, image):
    """Recompute the observer, SAFE continuity, delivery and pressure evidence from bytes."""
    grant = result["work_grant"]
    b = binding(grant, result)
    require(digest(grant["request"]) == digest(request) and b["state"] == result["state"]
            and b["pi_boot"] == result["pi_boot"] and b["observer"] == result["observer"]
            and b["installation"] == digest(result["candidate"]), "Changed Water service binding")
    plan = request["d04"]["plan"]
    item = result["item"]
    baseline = proof.verify_baseline(result["baseline"], plan["prior"]["state"])
    start = proof.verify_entry(item, plan, baseline, None)
    stage = result["candidate"]
    proof.verify_installation_option(stage, result["session"], result["pi_boot"])
    require(start["sha256"] == stage["collector_evidence"]["sha256"]
            and start == result["entry"] and start["boot"] == result["boot"]
            and result["application_run"] == recording[0].recipe.hello
            and result["retired"] == d04_attended._recording_digest(recording),
            "Changed Water entry or retirement")
    finish = proof.verify_safe(item["witness"], plan, start["history"], entry=False)
    observer, data = proof.verify_observer(item, profile="d04")
    runs = [start["run"], recording[0].recipe.hello, finish["run"]]
    require(len(set(runs)) == 3 and finish["boot"] == start["boot"]
            and finish["recovery_boot"] == start["recovery_boot"]
            and observer["id"] == result["observer"] and item["drain_s"] >= contract.PERF_DRAIN_S,
            "Incomplete Water recorder or SAFE continuity")
    analysis = d04_session.assess(*recording, dict(image=image, data=data, runs=runs, boot=start["boot"]))
    resources = analysis["resources"]
    require(sum(row["elapsed_ms"] for row in resources["record"]["sessions"]) + item["drain_s"] * 1000
            <= 1000 * (observer["closed"] - item["started"]), "Water recording exceeds observer lifetime")
    return dict(runs=runs, witness=finish, app=result["retired"], capture=digest(item),
                decisions=result["confirmations"], review=resources["review"], analysis=analysis)


def _work(owner, request, folder, bench, result, reader, watch, setup):
    target = folder / "water"
    target.mkdir()
    supervisor, ready = prepare_worker(owner, request, bench.status, bench.context, target, result["state"],
                                       bench.reviewer, bench.port_idle, bench.worker_entry)
    try:
        require(callable(supervisor.port_idle) and supervisor.confirm.reviewer == request["operator"]
                and supervisor.port_idle() is True, "Wrong Water panel or occupied UART")
        grant = dict(source=SUITE, session=owner.id, request=request, pi_boot=owner.boot,
                     setup=setup, geometry=ready["geometry"], development=ready["identity"], folder=str(target),
                     context=bench.context, plan=request["d04"]["plan"], stop_review=True,
                     state=result["state"], installation=digest(result["candidate"]),
                     observer=reader["id"], operator=request["operator"], reviewer=request["operator"])
        result.update(binding=digest(grant), observer=reader["id"], work_grant=grant)
        watch()
        b, token = _reserve(owner, grant, result)
        result["clearance"] = "unconfirmed"
        try:
            recording = supervisor.collect(owner, grant, result, token, watch)
        except Exception as exc:
            result["stop"] = str(exc)
            if supervisor.stopped is not None:
                def watch_inspection():
                    watch()
                    installed(request, b["state"])

                d04_inspection.inspect(owner, b, result, supervisor.stopped,
                                       lambda prompt: supervisor.review_stop(owner, watch_inspection, prompt))
                result["clearance"] = "clear"
            raise
        watch()
        try:
            result["decisions"] = d04_confirmations.verify(owner.conn, grant, result, recording[0])
            _clear(owner, b, supervisor, recording, result)
        except Exception:
            # Preserve a complete but rejected stream for offline diagnosis.
            # It cannot clear a hold or stand in for the sealed service.
            result["rejected_recording"] = base64.b64encode(d04_attended.recording_bytes(recording)).decode("ascii")
            raise
        return b, recording
    finally:
        retire_worker(supervisor)


def exercise(owner, request, folder, bench, result):
    """One owned item, under the existing pilot's outer release and postflight handler.

    install() must use dispatch_candidate so the journal owns the download.
    The caller's finally path still owes restore, even when installation fails.
    """
    approval = approved(owner, request)
    water.check_previous(owner.conn, owner.id, owner.boot)
    plan = request["d04"]["plan"]
    image = bench.image
    exit_evidence.check_image(image)
    require(bench.released.sha256 == plan["prior"]["state"]
            and folder.resolve(strict=True) == folder, "Wrong Water baseline or output folder")
    baseline = _release_bytes(bench.released)
    previous = proof.verify_baseline(baseline, bench.released.sha256)
    inhibited.initialize_work(owner)
    item = {}
    result.update(source=SUITE, status="failed", session=owner.id, pi_boot=owner.boot, baseline=baseline,
                  clearance="clear", item=item, admitted=False)
    owner.attendance_phase = "item-1"
    def live(seconds=0):
        inhibited.live(owner.conn, owner.id, approval, owner.boot, owner.clock, seconds)

    needed = plan["install_s"] + plan["items"][0]["seconds"] + batch.RESTORE
    live(needed)
    require(bench.continuity(True) == bench.released.sha256, "Lost Water baseline")
    # No observer, installation, work permit or rack hold while waiting for the operator.
    setup = d04_confirmations.review_setup(request, bench.reviewer, lambda: live(needed))
    if setup is None:
        result["setup_cancelled"] = approval
        raise ValueError("Water fixture not confirmed before installation")
    with inhibited.observe(folder, request["shared_python"], owner.clock, owner.id, water=True) as (proc, reader):
        item.update(observer=reader, started=owner.clock())
        live(needed)
        require(proc.poll() is None and bench.continuity(True) == bench.released.sha256, "Lost preflight")
        # dispatch_candidate annotates the public report *after* execute()
        # saves the immutable receipt. Keep the report intact and compare
        # every other field against the journal before preparing the worker.
        stage = dict(bench.install())
        require(stage.pop("source_commit") == plan["candidate"]["commit"], "Wrong pilot source commit")
        row = owner.conn.execute("""SELECT receipt FROM requests WHERE session=? AND id='candidate-1'
            AND kind='candidate' AND state='complete'""", (owner.id,)).fetchone()
        require(row and digest(stage) == digest(json.loads(row[0])), "Changed pilot installation receipt")
        result["candidate"] = stage
        state = result["state"] = bench.continuity(False)
        proof.verify_installation_option(stage, owner.id, owner.boot)
        installed_state = installed(request, state)
        target = stage["rom_identity"]
        require(stage["artifact_sha256"] == plan["candidate"]["sha256"]
                and stage["live_build_stamp"] == plan["candidate"]["build_stamp"]
                and target["usb_path"] == plan["usb"] and target["policy"] == plan["bench"]
                and target["predecessor_sha256"] == owner.release[1]
                and installed_state.payload["safe_evidence_sha256"] == stage["collector_evidence"]["sha256"],
                "Changed Water installation")
        item["entry"] = inhibited.safe_bytes(stage)
        start = proof.verify_entry(item, plan, previous, None)
        result.update(boot=start["boot"], entry=start)

        def watch():
            live()
            require(digest(contract.candidate_grant(request, 1)) == approval
                    and proc.poll() is None and not owner.closing(), "Water attendance or recorder lost")

        watch()
        live(plan["items"][0]["seconds"] + batch.RESTORE)
        b, recording = _work(owner, request, folder, bench, result, reader, watch, setup)
        saved = folder / "recording.json"
        with saved.open("xb") as stream:
            stream.write(d04_attended.recording_bytes(recording))
            stream.flush()
            os.fsync(stream.fileno())
        raw = saved.read_bytes()
        recording = decode_recording(raw)
        result["recording"] = base64.b64encode(raw).decode("ascii")
        require(d04_attended._recording_digest(recording) == result["retired"], "Changed saved Water recording")
        watch()
        live(batch.RESTORE)
        require(bench.continuity(False) == state, "Water installation lost before closing SAFE")
        owner.attendance_phase = "item-1-witness"
        item["witness"] = inhibited.safe_bytes(bench.collect("inhibited-item-1-witness"))
        begin = owner.clock()
        time.sleep(contract.PERF_DRAIN_S)
        item["drain_s"] = owner.clock() - begin
        watch()
    live()
    require(bench.continuity(False) == state, "Water custody lost after recorder drain")
    receipt = replay(request, result, recording, image)
    inhibited.seal(owner, b, receipt)
    result.update(status="review" if receipt["review"] else "passed", service=digest(receipt))
    return receipt


def verify_restoration(owner, result, receipt, state):
    """Check the outer owner's actual close receipt and the installed v1.3.1 SAFE bytes."""
    stages = owner.conn.execute("""SELECT id,kind,state,binding,receipt FROM requests
        WHERE session=? ORDER BY rowid""", (owner.id,)).fetchall()
    require([r[:4] for r in stages] == [
        ("candidate-1", "candidate", "complete", digest(owner.candidates[0])),
        ("close", "restore", "complete", digest(owner.release))]
        and digest(json.loads(stages[0][4])) == digest(result["candidate"])
        and state.role == "released" and state.payload["flash_transaction_id"] == owner.id,
        "Incomplete D04 release transaction")
    if receipt is not None:
        row = owner.conn.execute("""SELECT state,receipt,binding FROM inhibited_work_v1
            WHERE session=? AND step='item-1'""", (owner.id,)).fetchone()
        require(row and row[0] == "complete" and result["service"] == digest(receipt) == digest(json.loads(row[1]))
                and digest(json.loads(row[2])) == digest(binding(result["work_grant"], result))
                and receipt["app"] == result["retired"] and receipt["capture"] == digest(result["item"])
                and receipt["decisions"] == result["confirmations"], "Changed D04 service evidence")
    else:
        require("service" not in result, "Missing D04 service evidence")
        start = result["entry"]
        receipt = dict(runs=[start["run"]], witness=start)
        if "retired" in result:
            # A rejected debug capture can still include a completed app and
            # closing SAFE. Do not allow a release to reuse either identity.
            receipt["runs"].append(result["application_run"])
        if "witness" in result["item"]:
            finish = proof.verify_safe(result["item"]["witness"], result["work_grant"]["plan"],
                                       start["history"], entry=False)
            receipt.update(witness=finish)
            receipt["runs"].append(finish["run"])
    remote = dict(transaction_id=owner.id, stages=[json.loads(r[4]) for r in stages],
                  firmware_state_after=dict(sha256=state.sha256, role=state.role),
                  d04_close=_release_bytes(state))
    proof._verify_release(remote, state.sha256, receipt, c02=False, app_scope="d04")
    result["recovery"] = dict(verified=True, state=state.sha256, evidence=remote["d04_close"])
