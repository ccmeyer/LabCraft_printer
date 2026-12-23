"""Shared D04 parent/child protocol. No device selection or grant creation."""

from dataclasses import asdict
from hashlib import sha256
import json
import os
from pathlib import Path
from time import monotonic

from . import array_fixture, array_observer, d04, d04_confirmations, d04_inspection
from .batch import digest, locked, require


def _encode(item):
    return {"hex": item.hex()} if isinstance(item, bytes) else asdict(item)


def _decode(item):
    if set(item) == {"hex"}:
        return bytes.fromhex(item["hex"])
    if set(item) == {"progress", "resume", "plan"}:
        return array_observer.Snapshot(**item)
    return item


def freeze(value):
    if isinstance(value, list):
        return tuple(map(freeze, value))
    if isinstance(value, dict):
        return {k: freeze(v) for k, v in value.items()}
    return value


def recording(route, events, reopened):
    route = freeze(route)
    route["recipe"] = array_observer.Recipe(**route["recipe"])
    route["plate"] = array_fixture.Preview(**route["plate"])
    return d04.Route(**route), [array_observer.Event(**freeze(event)) for event in events], reopened


def send(pipe, kind, value):
    pipe.send_bytes(json.dumps([kind, value], default=_encode, allow_nan=False).encode())


def receive(pipe, kind, timeout=30, *, limit=65536):
    require(pipe.poll(timeout), "D04 peer timed out")
    name, value = json.loads(pipe.recv_bytes(limit), object_hook=_decode)
    require(name == kind, "Unexpected D04 peer response")
    return value


def ask(pipe, prompt, *, service=None):
    deadline = monotonic() + 30
    send(pipe, "question", prompt)
    while not pipe.poll(.05):
        require(monotonic() < deadline, "D04 decision timed out")
        if service is not None:
            service()
    reply = receive(pipe, "answer", 0)
    require(monotonic() < deadline, "D04 decision timed out")
    return reply


def complete(pipe, worker, result, recording, sent):
    """Attest after the app's disconnect, before the owned child exits."""
    worker.retired()
    require(not worker.adapter.collector.reader.isRunning(), "Reader still active")
    route, events, reopened = recording
    value = dict(route=route, events=events, reopened=reopened, sent=sent, confirmations=result["confirmations"])
    # Serialize once so the parent can verify the whole transfer before decoding the trace.
    raw = json.dumps(value, default=_encode, sort_keys=True, allow_nan=False).encode()
    with locked(worker.permit.db):
        worker.permit.check()
        worker.permit.db.execute("""CREATE TABLE IF NOT EXISTS d04_transfer_v1(
            session TEXT PRIMARY KEY, worker INTEGER, fingerprint TEXT)""")
        worker.permit.db.execute("INSERT INTO d04_transfer_v1 VALUES(?,?,?)",
                                 (worker.permit.session, os.getpid(), sha256(raw).hexdigest()))
    pipe.send_bytes(raw)


def run_water(pipe, worker, peer, grant, result, ask):
    """Use reader feedback. Only an explicit operator refusal supports a stop receipt."""
    refused = None

    def review(prompt, service):
        nonlocal refused
        reply = ask(prompt, service)
        if reply is None:
            refused = prompt
        return reply

    try:
        return peer.run(worker, grant, result, review)
    except ValueError:
        if not grant.get("stop_review") or not refused or refused["stage"] == "fixture":
            raise
        fingerprint = d04_inspection.stopped(worker, peer.link, refused)
        send(pipe, "stopped", fingerprint)
        return None


class Supervisor:
    """Wait for the exact owned worker. Retain the hold on any missing witness."""

    def __init__(self, process, pipe, confirm, *, port_idle=None):
        self.process, self.pipe, self.confirm = process, pipe, confirm
        self.completed = False
        self.port_idle = port_idle
        self.stopped = None
        self.monitored = False

    def contact(self, owner, watch):
        watch()
        if self.monitored:
            # Only the external attendance monitor may renew a Pi lease.
            from . import inhibited
            now = inhibited.live(owner.conn, owner.id, owner.inhibited_grant, owner.boot, owner.clock)
            require(now < self.deadline, "D04 child timeout")
            return
        now = owner.clock()
        require(now < self.deadline, "D04 child timeout")
        with locked(owner.conn):
            changed = owner.conn.execute("""UPDATE inhibited_contact_v1 SET contact=?
                WHERE session=? AND contact IS NOT NULL AND ?-contact BETWEEN 0 AND 2.999999""",
                (now, owner.id, now))
            require(changed.rowcount == 1, "D04 contact expired")

    def wait(self, owner, watch):
        while True:
            self.contact(owner, watch)
            if self.pipe.poll(.1):
                return
            require(self.process.is_alive(), "D04 worker lost")

    def collect(self, owner, grant, result, token, watch):
        if grant["operator"] != "simulated":
            from . import d04_monitored
            require(d04_monitored.binding(grant, result)["approval"] == d04_monitored.approved(owner, grant["request"]),
                    "Unbound Water supervisor")
            self.monitored = True
        else:
            require(owner.boot == "mock-host", "Wrong D04 simulation host")
        require(not self.completed
                and self.stopped is None and not hasattr(self, "deadline")
                and self.process.is_alive() and owner.id == grant["session"]
                and digest(grant) == result["binding"], "Wrong D04 process or session")
        self.deadline = min(owner.expires - owner.reserve, owner.clock() + grant["plan"]["items"][0]["seconds"])
        db = Path(owner.conn.execute("PRAGMA database_list").fetchone()[2])
        child_result = result
        if self.monitored:
            child_result = {k: result[k] for k in ("session", "source", "binding", "entry", "boot")}
        send(self.pipe, "claim", dict(grant=grant, result=child_result, token=token, uri=db.as_uri() + "?mode=rw"))
        decisions = []
        for stage in d04_confirmations.CHECKS:
            self.wait(owner, watch)
            prompt = receive(self.pipe, "question", 0)
            row = owner.conn.execute("""SELECT w.worker,c.prompt,c.decision FROM inhibited_work_v1 w
                JOIN d04_confirmation_v1 c ON c.session=w.session
                WHERE w.session=? AND w.state='claimed' AND w.parent=? AND c.stage=?""",
                (owner.id, os.getpid(), stage)).fetchone()
            require(row and row[0] == self.process.pid and row[2] is None
                    and digest(json.loads(row[1])) == digest(prompt)
                    == digest(d04_confirmations.prompt_for(grant, stage, prompt["nonce"])),
                    "Changed D04 worker or confirmation")
            if "reviewer" in grant:
                def monitor():
                    self.contact(owner, watch)
                    require(self.process.is_alive() and not self.pipe.poll(0),
                            "Lost or unexpected worker activity during review")
                try:
                    # Deliver the original checked response to the exact same question.
                    if stage == "fixture" and self.monitored:
                        reply = grant["setup"]["answer"]
                    else:
                        reply = self.confirm.review(prompt, monitor)
                    monitor()
                except BaseException:
                    if self.process.is_alive():
                        try:
                            send(self.pipe, "answer", None)
                        except OSError:
                            pass
                    raise
            else:
                reply = self.confirm(prompt)
                watch()
            decisions.append((stage, json.dumps(prompt, sort_keys=True),
                              None if reply is None else json.dumps(reply, sort_keys=True)))
            send(self.pipe, "answer", reply)
            if reply is None and grant.get("stop_review") and stage != "fixture":
                # A clean exit alone is insufficient. Require this private
                # channel's acknowledgement of the committed, fenced claim.
                self.wait(owner, watch)
                fingerprint = receive(self.pipe, "stopped", 0)
                self.process.join(2)
                require(self.process.exitcode == 0, "D04 worker did not stop cleanly")
                self.pipe.close()
                self.stopped = d04_inspection.StoppedWorker(
                    owner, self.process, self.pipe, fingerprint, digest(prompt), digest(decisions),
                    grant["reviewer"], self.port_idle)
            require(reply is not None, "Operator stopped the Water review")

        self.wait(owner, watch)
        raw = self.pipe.recv_bytes(16 * 1024 * 1024)
        self.process.join(5)
        require(self.process.exitcode == 0, "Unverified D04 worker exit")
        row = owner.conn.execute("SELECT worker,fingerprint FROM d04_transfer_v1 WHERE session=?",
                                 (owner.id,)).fetchone()
        require(row == (self.process.pid, sha256(raw).hexdigest()), "Changed child recording")
        packet = json.loads(raw, object_hook=_decode)
        result["confirmations"] = packet["confirmations"]
        route, events, reopened = recording(packet["route"], packet["events"], packet["reopened"])
        d04_confirmations.verify(owner.conn, grant, result, route)
        self.hello, self.sent = route.recipe.hello, packet["sent"]
        self.completed = True
        return route, events, reopened

    def review_stop(self, owner, watch, prompt):
        def monitor():
            self.contact(owner, watch)
            require(not self.completed and self.stopped.owner is owner
                    and self.confirm.reviewer == self.stopped.reviewer, "Changed D04 stop reviewer")

        monitor()
        reply = self.confirm.inspect(prompt, monitor)
        monitor()
        return reply

    def verify_return(self):
        # The owner independently replays return, closure and all bytes before
        # sealing the service. Never admit recovery on process exit alone.
        require(self.completed and self.process.exitcode == 0, "Incomplete D04 worker")
