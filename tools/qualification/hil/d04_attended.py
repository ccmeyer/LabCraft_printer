"""D04 attended protocol rehearsal in an isolated journal. No Pi dispatch or device access."""

from contextlib import closing
from dataclasses import asdict
from hashlib import sha256
import json
import secrets
import sqlite3
from types import SimpleNamespace

from . import d04_confirmations, d04_inspection, d04_qualification as water, d04_session, d04_simulation
from . import exit_evidence, inhibited, inhibited_evidence
from .batch import digest, locked, require

SUITE = "simulated-d04-worker-v1"


def _plan():
    image, stamp = exit_evidence.BUILD
    return water.preview(dict(commit="simulation", sha256=image, build_stamp=stamp))


def _binding(grant, result):
    plan = _plan()
    geometry = grant["geometry"]
    require(grant["source"] == result["source"] == d04_simulation.SOURCE
            and grant["session"] == result["session"] and grant["operator"] == "simulated"
            and digest(grant["plan"]) == digest(plan) and grant["candidates"] == [list(exit_evidence.BUILD)]
            and grant["release"] == plan["release"] and grant["max_attempts"] == 1
            and result["binding"] == digest(grant) and result["admitted"] is False,
            "Unbound D04 simulation")
    claim = inhibited_evidence.claim(grant, "item-1", result["entry"], result["boot"])
    return dict(suite=SUITE, claim=claim, plan=plan, approval=result["binding"], pi_boot="mock-host",
                machine_uuid=geometry["machine_uuid"], store=geometry["store_id"], geometry=digest(geometry),
                observer=grant["observer"], operator=grant["operator"])


def _reserve(owner, grant, result):
    binding = _binding(grant, result)
    seconds = binding["plan"]["items"][0]["seconds"]
    db = owner.conn
    token = secrets.token_hex(32)
    with locked(db):
        now = owner.clock()
        require(owner.id == grant["session"] and owner.boot == binding["pi_boot"]
                and not owner.recovery_only, "Unexpected D04 owner")
        inhibited.live(db, owner.id, binding["approval"], owner.boot, now, seconds)
        row, = db.execute("SELECT id,state,binding,receipt FROM requests WHERE session=?", (owner.id,))
        require(row[:3] == ("candidate-1", "complete", digest(grant["candidates"][0]))
                and digest(json.loads(row[3])) == digest(dict(boot=result["boot"], entry=result["entry"]))
                and not db.execute("SELECT 1 FROM inhibited_work_v1 WHERE session=?", (owner.id,)).fetchone(),
                "Missing D04 installation or spent permission")
        hold(owner, binding, token, now + seconds)
    return binding, token


def hold(owner, binding, token, deadline):
    """Reserve rack and worker atomically before any UART open."""
    db = owner.conn
    require(db.in_transaction, "Rack hold requires a reservation transaction")
    db.execute("""CREATE TABLE IF NOT EXISTS hil_rack_hold_v1 (
        session TEXT PRIMARY KEY, binding TEXT NOT NULL, clearance TEXT)""")
    db.execute("INSERT INTO hil_rack_hold_v1(session,binding) VALUES(?,?)", (owner.id, digest(binding)))
    inhibited.issue_work(owner, binding, token, deadline)


class Worker:
    """Use a second connection, exactly one claim and the attended lock on every write."""

    def __init__(self, db, grant, result, token, adapter, watch):
        self.permit = inhibited.ServicePermit(db, grant["session"], token)
        self.monitored = grant["source"] != d04_simulation.SOURCE
        if self.monitored:
            from .d04_monitored import binding
        else:
            binding = _binding
        require(digest(self.permit.binding) == digest(binding(grant, result))
                and digest(asdict(adapter.collector.geometry)) == self.permit.binding["geometry"],
                "Changed D04 worker, store or geometry")
        self.binding_digest = digest(self.permit.binding)
        self.adapter = adapter
        self.watch = watch
        adapter.watch = self.check
        self.writes = 0
        self.confirmations = None

    def _hold(self):
        require(self.permit.db.execute(
            "SELECT binding,clearance FROM hil_rack_hold_v1 WHERE session=?",
            (self.permit.session,)).fetchone() == (self.binding_digest, None), "Lost D04 rack hold")

    def check(self):
        self.watch()
        self.permit.check()
        self._hold()

    def transmit(self, frame, write):
        frame = bytes(frame)
        try:
            if self.confirmations is not None:
                require(not self.confirmations.busy, "Command during D04 confirmation")
                self.confirmations.app.check()
            self.adapter.before_write(frame)

            def send():
                self._hold()
                if self.adapter.collector.returned:
                    self.adapter.verify_return()
                require(write(frame) == len(frame), "Incomplete D04 write")
                self.writes += 1

            self.permit.write(send)
            return len(frame)
        except (Exception, KeyboardInterrupt) as exc:
            self.adapter.collector.stop(exc)
            raise

    def connect(self, peer, grant, result, development, ask):
        from .d04_link import ApplicationMachine
        link = peer.link
        require(development is getattr(link.board, "development", None)
                and ("development" in grant) == (development is not None),
                "Wrong D04 application composition")
        if self.monitored:
            from .d04_monitored import check_child
            require(isinstance(link.board, ApplicationMachine) and link.board.status_dispatch,
                    "Monitored Water requires reader feedback")
            check_child(self, development, grant)
        else:
            require(getattr(development, "installation", None) is None, "Cannot use a simulated Water permit")
        if development is not None:
            self.confirmations = d04_confirmations.Confirmations(self, grant, result, development, ask)
        if isinstance(link.board, ApplicationMachine):
            link.board.connect_water(link, self)
        else:
            peer.transmit = self.transmit

    def retired(self):
        self.check()
        c = self.adapter
        c.verify_return()
        require(self.writes and c.closed and c.confirmed and c.collector.returned and not c.uncertain
                and not c.collector.failure and not c.collector.controller.rack_recovery_required(),
                "Unverified D04 retirement")
        if self.confirmations is not None:
            self.confirmations.app.check()
            self.confirmations.retire()


def recording_bytes(recording):
    def encode(value):
        return dict(hex=value.hex()) if isinstance(value, bytes) else asdict(value)
    data = json.dumps(recording, default=encode, sort_keys=True, allow_nan=False, separators=(",", ":"))
    return data.encode()


def _recording_digest(recording):
    return sha256(recording_bytes(recording)).hexdigest()


def _receipt(binding, result, recording):
    receipt = dict(status="passed", worker=digest(binding), closing=digest(result["closing"]),
                   recording=_recording_digest(recording))
    if "confirmations" in result:
        receipt["confirmations"] = result["confirmations"]
    return receipt


def verify_work(db, grant, result, recording, *, held=False):
    """Recheck the durable permission and the exact recording before considering recovery."""
    row, = db.execute("""SELECT step,request,binding,state,receipt FROM inhibited_work_v1
                         WHERE session=?""", (grant["session"],))
    binding = _binding(grant, result)
    require(db.execute("SELECT binding,boot FROM sessions WHERE id=?", (grant["session"],)).fetchone()
            == (binding["approval"], binding["pi_boot"]), "Changed D04 owner")
    require(row[:2] == ("item-1", binding["claim"]["request"]) and row[3] == "complete"
            and digest(json.loads(row[2])) == digest(binding), "D04 service incomplete or changed")
    if "development" in grant:
        d04_confirmations.verify(db, grant, result, recording[0])
    receipt = _receipt(binding, result, recording)
    require(json.loads(row[4]) == receipt and result["service"] == digest(receipt),
            "Changed D04 service receipt or recording")
    expected = None if held else result["service"]
    require(db.execute("SELECT binding,clearance FROM hil_rack_hold_v1 WHERE session=?",
                       (grant["session"],)).fetchone() == (digest(binding), expected), "Changed D04 rack hold")


class Attended(d04_simulation.Rehearsal):
    """A single fake child in a disposable owner. A claimed service alone never proves clearance."""

    def __init__(self, geometry, *, clock, inspect_stop=None, development=None, ask=None):
        super().__init__(geometry, clock=clock)
        self.development, self.ask = development, ask
        if development is not None:
            require(development.geometry == geometry and callable(ask), "Missing D04 operator or store")
            self.grant["development"] = development.identity()
        self.inspect_stop = inspect_stop
        self.link = None
        self.grant.update(operator="simulated", plan=_plan(), observer=secrets.token_hex(16))
        self.started = False

    def service(self, owner, bench, result, watch):
        inhibited.initialize_work(owner)
        bench.contact_owner(owner, self.grant["observer"])
        binding, token = _reserve(owner, self.grant, result)
        self.started = True
        self.collect(owner, bench, result, watch, token)
        require(bench.safe_to_reset() is True, "Missing D04 clearance")
        d04_session.assess(*self.recording)
        if "development" in self.grant:
            d04_confirmations.verify(owner.conn, self.grant, result, self.recording[0])
        watch()
        receipt = _receipt(binding, result, self.recording)
        inhibited.seal(owner, binding, receipt)
        result["service"] = digest(receipt)

    def collect(self, owner, bench, result, watch, token):
        uri = (self.folder / "sessions.sqlite").as_uri() + "?mode=rw"
        with closing(sqlite3.connect(uri, uri=True, timeout=.25)) as db:
            self.link = bench.peer.link
            worker = Worker(db, self.grant, result, token, self.link.capture, watch)
            worker.connect(bench.peer, self.grant, result, self.development, self.ask)
            super().service(owner, bench, result, worker.check)
            worker.retired()

    def clear_for_restore(self, owner, bench, result):
        if self.started and self.inspect_stop is not None and result.get("stop"):
            binding = _binding(self.grant, result)

            def check_owner():
                bench.watch(result["boot"])
                require(self.link is not None and self.link is bench.peer.link
                        and _binding(self.grant, result) == binding, "D04 application or grant changed")

            def confirm(prompt):
                answer = self.inspect_stop(prompt)
                check_owner()
                return answer

            check_owner()
            return d04_inspection.inspect(owner, binding, result, self.link, confirm)
        if super().clear_for_restore(owner, bench, result) is not True:
            return False
        if self.started:
            with locked(owner.conn):
                verify_work(owner.conn, self.grant, result, self.recording, held=True)
                bench.peer.capture.verify_return()
                changed = owner.conn.execute("""UPDATE hil_rack_hold_v1 SET clearance=?
                    WHERE session=? AND binding=? AND clearance IS NULL""",
                    (result["service"], owner.id, digest(_binding(self.grant, result))))
                require(changed.rowcount == 1, "Missing D04 rack hold")
        return True


class Supervised(Attended):
    """Replay a spawned Water worker in the same disposable owner and rack hold."""

    def __init__(self, geometry, *, clock, supervisor, development):
        super().__init__(geometry, clock=clock)
        self.supervisor = supervisor
        self.grant["development"] = development
        if hasattr(supervisor.confirm, "review"):
            self.grant["reviewer"] = supervisor.confirm.reviewer
        if supervisor.port_idle is not None:
            require("reviewer" in self.grant and callable(supervisor.port_idle)
                    and callable(getattr(supervisor.confirm, "inspect", None)),
                    "Missing D04 inspection observer")
            self.grant["stop_review"] = True

    def collect(self, owner, bench, result, watch, token):
        peer = self.supervisor
        try:
            recording = peer.collect(owner, self.grant, result, token, watch)
        except Exception:
            if peer.stopped is not None:
                self.link = peer.stopped
                bench.peer = SimpleNamespace(link=self.link)
                self.inspect_stop = lambda prompt: peer.review_stop(owner, watch, prompt)
            raise
        bench.peer = SimpleNamespace(capture=peer, sent=peer.sent)
        bench.app = lambda watch: recording
        d04_simulation.Rehearsal.service(self, owner, bench, result, watch)
