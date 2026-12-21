"""One offline owner, two isolated synthetic workloads, one simulated restart."""
from contextlib import closing, redirect_stdout
import json
import multiprocessing
import os
from pathlib import Path
import sqlite3
import tempfile
import time
from uuid import uuid4

from tools import pi_hil_session as hil
from ..app_mcu_report import evidence_bytes
from . import attended, batch, batch_evidence as proof


def _worker(channel, folder, bound, claim):
    from tests.fakes.hil_batch import service_event
    from .simulation import run_peer

    with channel:
        token = channel.recv()
    db = (folder.parent / "sessions.sqlite").as_uri() + "?mode=rw"
    with closing(sqlite3.connect(db, uri=True)) as conn:
        batch.require(folder.name == claim["step"], "Wrong child evidence directory")
        permit = batch.Permit(conn, bound, claim, token, time.monotonic)
        item = bound["plan"]["items"][int(claim["step"] == "item-2")]
        with (folder / "events.jsonl").open("x", encoding="utf8") as stream, \
                (folder / "application.txt").open("x", encoding="utf8") as output, redirect_stdout(output):
            stream.write(json.dumps(claim) + "\n")
            if "action" in item:
                trial = attended.select(item["action"])
                events = run_peer(trial.plan, folder, permit=permit, stream=stream)
                trial.confirm(events)
            else:
                for i, case in enumerate(item["checks"], 1):
                    event = service_event(case, 100 * int(claim["step"][-1]) + i)
                    permit.write(lambda: stream.write(json.dumps(event) + "\n"))
            permit.check()


def _child(owner, bound, bench, folder, claim, start):
    def supervise():
        bench.contact()
        bench.identity(bound, bound["plan"]["image"])
        bench.require_reader(folder)
        if bound["plan"]["profile"] in batch.POWERED_PROFILES:
            bench.watch()
            batch.require(owner.clock() - bench.app_started < bound["plan"]["app_s"], "App deadline")
        batch.require(bench.boot == start["boot"], "Unexpected boot during workload")
        batch.check_owner(owner.conn, bound, owner.clock())

    supervise()
    ctx = multiprocessing.get_context("spawn")
    receive, send = ctx.Pipe(duplex=False)
    child = ctx.Process(target=_worker, args=(receive, folder, bound, claim))
    with send, receive:
        child.start()
        bench.children += 1
        try:
            supervise()
            worker = child.pid
            token = batch.issue(owner, bound, claim, worker, start)
            supervise()
            send.send(token)
            while child.is_alive():
                supervise()
                batch.heartbeat(owner, claim)
                child.join(0.2)
            batch.require(child.exitcode == 0, "Simulation child failed")
            supervise()
        finally:
            if child.is_alive():
                child.terminate()
                child.join(2)
            if child.is_alive():
                child.kill()
                child.join(2)
            if not child.is_alive():
                bench.children -= 1
                child.close()
    return worker


def _reset(owner, bound, previous, bench, report):
    claim = batch.binding(bound, "reset-only", previous["boot"], previous)
    token = batch.issue(owner, bound, claim, os.getpid(), previous)
    permit = batch.Permit(owner.conn, bound, claim, token, owner.clock, reset=True)
    report["reset"] = dict(status="uncertain", claim=claim)
    permit.spend_reset()
    # Serialize the final stop check with a concurrent close. Spending the
    # claim never grants a later retry, including after an interrupted pulse.
    with batch.locked(owner.conn):
        bench.contact()
        permit.check(spent=True)
        if bound["plan"]["profile"] in batch.POWERED_PROFILES:
            proof.recheck_item(bench.folder / "item-1", bound, report["installation"], previous)
            bench.require_reader(bench.folder / "item-2")
            batch.check_owner(owner.conn, bound, owner.clock(), batch.reserve(bound, "reset-only"))
            permit.check(spent=True)
        result = bench.start(bound, 2, claim=claim)
    if bound["plan"]["profile"] in batch.POWERED_PROFILES:
        result = bench.entry(2, result)
    report["reset"] = result
    try:
        bench.contact()
        proof.check_start(bound, result, 2, previous)
        batch.seal(owner, bound, claim, result)
    except Exception:
        result["status"] = "unverified"
        raise
    return result


def _exercise(owner, bound, folder, bench, result):
    plan = bound["plan"]
    powered = plan["profile"] in batch.POWERED_PROFILES
    image = plan["image"]
    batch.initialize(owner)
    previous = None
    for index in (1, 2):
        step = f"item-{index}"
        target = folder / step
        bench.contact()
        bench.preflight(bound, image if previous else batch.RELEASE[1])
        needed = batch.reserve(bound, "reset-only" if previous else "install")
        batch.check_owner(owner.conn, bound, owner.clock(), needed)
        bench.observe(target, index)
        bench.contact()
        bench.require_reader(target)
        # Observer setup can outlive preflight. Recheck before journaling an attempt.
        bench.preflight(bound, image if previous else batch.RELEASE[1])
        if index == 1:
            def install():
                with batch.locked(owner.conn):
                    batch.check_owner(owner.conn, bound, owner.clock(), batch.reserve(bound, "install"))
                    transfer = bench.start(bound, 1)
                return bench.entry(1, transfer) if powered else transfer

            start = owner.execute("candidate-1", "candidate", bound["candidates"][0], install,
                                  timeout_s=plan["install_s"])
            result["installation"] = start
            try:
                proof.check_start(bound, start, index)
            except Exception:
                start["status"] = "unverified"
                raise
        else:
            # Recheck the first sealed member under custody before spending the reset.
            proof.recheck_item(folder / "item-1", bound, result["installation"], previous)
            bench.require_reader(target)
            start = _reset(owner, bound, previous, bench, result)
        bench.preflight(bound, image)
        batch.require(bench.boot == start["boot"], "Boot changed before child")
        batch.check_owner(owner.conn, bound, owner.clock(), batch.reserve(bound, step))
        claim = batch.binding(bound, step, start["boot"], start)
        result["items"][index-1] = dict(status="failed", claim=claim)
        if powered:
            from .powered import check_file
            check_file(target / "entry.json", start)
            bench.verified_boot = start["boot"]
            bench.begin_app()
            batch.check_owner(owner.conn, bound, owner.clock(), batch.reserve(bound, step))
        worker = _child(owner, bound, bench, target, claim, start)
        events = [json.loads(row) for row in (target / "events.jsonl").read_bytes().splitlines()[1:]]
        witness = bench.drain(index, claim, events)
        if powered:
            witness["worker"] = worker
        result["items"][index-1]["witness"] = witness
        bench.contact()
        bench.preflight(bound, image)
        checked = proof.check_item(target, bound, start, claim, witness)
        if powered:
            batch.require(owner.clock() - bench.app_started <= plan["items"][index-1]["seconds"],
                          "Item validation exceeded slot")
            bench.quiet = True
            bench.previous = checked
            if index == 1:
                batch.check_owner(owner.conn, bound, owner.clock(), batch.reserve(bound, "handoff"))
        result["items"][index-1] = checked
        batch.seal(owner, bound, claim, checked)
        bench.contact()
        batch.require(checked["status"] == "passed", f"{step} requires review or failed")
        previous = checked


def simulate_session(profile):
    from tests.fakes.hil_batch import Bench

    bound = batch.grant(profile, str(uuid4()), time.monotonic())
    folder = Path(tempfile.mkdtemp(prefix="labcraft-hil-batch-")).resolve()
    result = dict(source=batch.SOURCE, grant=bound, approval=batch.digest(bound), status="failed",
                  installation=None, reset=None, stop=None, recovery={"status": "not needed"},
                  items=[dict(status="skipped"), dict(status="skipped")])
    with hil.PiHilSession.open(folder, bound["session"], bound, boot=bound["boot"],
                               clock=time.monotonic, duration=batch.MAXIMUM, reserve=batch.RECOVERY,
                               recovery_binding={"release": batch.RELEASE}) as owner:
        if profile in batch.POWERED_PROFILES:
            from tests.fakes.powered_pair import PoweredBench
            bench = PoweredBench(owner, bound, folder)
        else:
            bench = Bench()
        try:
            _exercise(owner, bound, folder, bench, result)
        except (Exception, KeyboardInterrupt) as exc:
            result["stop"] = f"{type(exc).__name__} {exc}"
        finally:
            bench.observer = None
            attempted = owner.conn.execute("SELECT 1 FROM requests WHERE session=? AND kind='candidate'",
                                           (owner.id,)).fetchone()
            verified = not attempted
            if attempted:
                try:
                    bench.preflight(bound, bound["plan"]["image"])
                    expected_boot = bench.boot + 1
                    recovery = owner.execute("close", "restore", owner.release,
                                             lambda: bench.restore(bound), timeout_s=batch.RESTORE)
                    result["recovery"] = recovery
                    proof.check_restore(bound, recovery)
                    if profile in batch.POWERED_PROFILES:
                        from .powered import check_file, check_recovery
                        check_file(folder / "release.json", recovery)
                        check_recovery(recovery, bench.previous)
                        batch.require(owner.clock() <= min(owner.expires, bound["started"] + batch.MAXIMUM,
                                                          recovery["restore_started"] + batch.RESTORE),
                                      "Recovery deadline exceeded")
                    batch.require(recovery["boot"] == bench.boot == expected_boot, "Wrong recovery boot")
                    bench.preflight(bound, batch.RELEASE[1])
                    verified = True
                except (Exception, KeyboardInterrupt) as exc:
                    result["recovery"].update(status="unverified", error=str(exc))
                    if not result["stop"]:
                        result["stop"] = f"Recovery unverified: {exc}"
            if not result["stop"]:
                try:
                    bench.contact()
                except ValueError as exc:
                    result["stop"] = str(exc)
            if not result["stop"] and owner.conn.execute(
                    "SELECT close_requested FROM sessions WHERE id=?", (owner.id,)).fetchone()[0]:
                result["stop"] = "Session closed early"
            result.update(downloads=bench.downloads, resets=bench.resets,
                          elapsed_s=owner.clock() - bound["started"])
            if verified and not result["stop"]:
                try:
                    proof.verify(folder, result)
                    result["status"] = "passed"
                except Exception as exc:
                    result["stop"] = f"Replay failed {exc}"
            owner.finish(result, verified=verified)
    with (folder / "session.json").open("xb") as stream:
        stream.write(evidence_bytes(result))
    replay = proof.replay_session(folder)
    return dict(source=batch.SOURCE, authority="offline only", folder=str(folder), profile=profile,
                items=[s["status"] for s in result["items"]], stop=result["stop"],
                downloads=bench.downloads, resets=bench.resets, recovery=result["recovery"]["status"],
                status=replay["status"], replay=replay)
