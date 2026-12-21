"""Read-only checks for synthetic HIL-8B receipts. Never establishes hardware state."""
from contextlib import closing
from hashlib import sha256
import json
import sqlite3

from tools import firmware_safe_hil as safe, hil_pilot_contract as contract, pressure_performance_log
from tools.pi_hil_session import hil_lookup
from .. import app_pressure_report as pressure, production_service as service
from . import attended, peaks, replay
from .batch import ORDER, POWERED_PROFILES, RELEASE, SOURCE, binding, digest, receipt, require, validate

MAX_CAPTURE = 1024 * 1024
RELEASE_STAMP = contract.INHIBITED_RELEASE_STAMP
# Fixture labels only. No physical reset signature has been qualified.
CAUSES = ("simulated-install", "simulated-reset-only", "simulated-restore")


def check_safe(raw, boot, stamp, cause):
    safe.validate_safe_report(raw)
    contract.pilot_live_stamp(raw, stamp)
    require(contract.safe_boot_count(raw) == boot and type(boot) is int
            and raw["cause"] == cause and raw["crash_pending"] is False
            and raw["watchdog"] is False, "Wrong boot, reset cause or crash state")


def check_start(bound, start, index, previous=None):
    validate(bound)
    plan = bound["plan"]
    raw = start["safe"]
    # Fixture SAFE identifiers are generated per session and boot, even if HELLO repeats.
    expected_run = int(digest([bound["session"], index])[:7], 16) + 1
    require(raw["run_id"] == expected_run and start["status"] == "passed"
            and start["approval"] == digest(bound)
            and start["image"] == plan["image"] and start["observer"] == f"reader-{index}"
            and start["downloads"] == 1 and start["ready"] is True, "Wrong image or observer")
    if plan["profile"] in POWERED_PROFILES:
        from .powered import check_entry
        check_entry(bound, start, index, previous)
    else:
        check_safe(raw, start["boot"], plan["stamp"], CAUSES[index-1])
    contract.verify_passive_startup(start["idle"], raw["run_id"])
    if index == 1:
        require(start["readback"] == plan["image"] and start["prior"] == RELEASE[1]
                and start["request"] == "candidate-1", "Unverified candidate installation")
    else:
        require(previous["status"] == "passed" and start["boot"] == previous["boot"] + 1
                and start["claim"] == binding(bound, ORDER[1], previous["boot"], previous)
                and start["mode"] == plan["reset"] and "readback" not in start,
                "Missing or invalid single reset")


def check_boundary(proof):
    # A fixture witness is separate from SAFE, shutdown and elapsed time.
    require(proof == dict(pressure="ambient", motion="stationary", valves="closed",
                          drives="idle", switches="released", clearance="clear",
                          fixture="unchanged", pending="none", fault="none",
                          children="none", custody="exclusive"), "Unverified stop or fixture")


def check_item(folder, bound, start, claim, witness):
    index = int(claim["step"][-1])
    item = bound["plan"]["items"][index-1]
    boot = start["boot"]
    require(claim == binding(bound, ORDER[2*(index-1)], boot, start), "Mismatched child binding")
    if bound["plan"]["profile"] not in POWERED_PROFILES:
        check_safe(witness["safe"], boot, bound["plan"]["stamp"], CAUSES[index-1])
    else:
        from .powered import check_file
        for role, source in (("entry", start), ("witness", witness)):
            check_file(folder / (role + ".json"), source)
    check_boundary(witness["boundary"])
    require(witness["safe"]["run_id"] == start["safe"]["run_id"] + 9
            and witness["observer"] == start["observer"]
            and witness["capture_ms"] >= witness["drain_ms"] >= 1100
            and witness["request"] == claim["request"], "Incomplete observer handoff")
    log = folder / "pressure-performance.log"
    require(log.is_file() and not log.is_symlink() and 0 < log.stat().st_size <= MAX_CAPTURE,
            "Invalid recorder size")
    recording = log.read_bytes()
    data = (folder / "events.jsonl").read_bytes()
    identity, *events = [json.loads(line) for line in data.splitlines()]
    require(identity == claim, "Wrong events owner")
    app = "action" in item
    if app:
        trial = attended.select(item["action"])
        checks = trial.confirm(events)
        pairs = pressure.PAIRS if trial.case.action == pressure.SUSTAINED else 0
        runs = [events[0]["seq"]]
    else:
        checks = service.analyze(events)
        pairs = None
        runs = [row["details"]["run_id"] for row in checks]
    ids = [start["safe"]["run_id"], *runs, witness["safe"]["run_id"]]
    plan = bound["plan"]
    version = plan["recorder"]
    build = (plan["image"], plan["stamp"]) if version == 4 else None
    measured = pressure_performance_log.verify(recording, ids, app_pairs=pairs, recorder_version=version,
                                               recorder_build=build)
    sessions = measured["sessions"]
    if bound["plan"]["profile"] in POWERED_PROFILES:
        from .powered import check_witness
        check_witness(bound, start, witness, index, sessions)
    screening = peaks.screen_campaign(sessions, app=app)
    verdict = dict(status="passed", review=list(screening["review"]))
    if app:
        # Synthetic host latency is not a Pi measurement. Still compare both status streams.
        observed = [sum(e["kind"] == "status" and k in e for e in events) for k in ("cmd_depth", "P")]
        require(observed == sessions[1]["sent"], "App and recorder status totals differ")
        verdict = replay.assess(trial.case, trial.plan, events, checks, sessions[1], synthetic=True)
        verdict["review"].extend(screening["review"])
        if version == 4:
            from .inhibited_evidence import recorder_costs
            verdict["recorder"] = recorder_costs(measured, recording, witness["drain_ms"] / 1000)
    if verdict["status"] == "passed" and verdict["review"]:
        verdict["status"] = "review"
    return dict(claim=claim, boot=boot, status=verdict["status"], assessment=verdict,
                witness=witness, runs=ids, checks=checks, events_sha256=sha256(data).hexdigest(),
                recorder_sha256=measured["sha256"])


def check_restore(bound, recovery):
    require(recovery["status"] == "passed" and recovery["approval"] == digest(bound)
            and recovery["release"] == RELEASE and recovery["readback"] == RELEASE[1]
            and recovery["request"] == "close" and recovery["final_status"] == "released"
            and recovery["protected"] == bound["protected"], "Release verification failed")
    if bound["plan"]["profile"] in POWERED_PROFILES:
        raw = recovery["safe"]
        safe.validate_safe_report(raw)
        contract.pilot_live_stamp(raw, RELEASE_STAMP)
        require(contract.safe_boot_count(raw) == recovery["boot"] and not raw["reset_report"]
                and all(c["pass"] is True for c in raw["host_checks"]), "Failed release SAFE")
    else:
        check_safe(recovery["safe"], recovery["boot"], RELEASE_STAMP, CAUSES[2])
    check_boundary(recovery["boundary"])


def recheck_item(folder, bound, start, saved):
    require(saved["status"] == "passed", "Item failed, skipped or needs review")
    actual = check_item(folder, bound, start, saved["claim"], saved["witness"])
    require(digest(actual) == digest(saved), "Independent item replay disagrees")


def verify(folder, report):
    bound = report["grant"]
    validate(bound)
    require(report["source"] == SOURCE and report["approval"] == digest(bound)
            and not report["stop"] and len(report["items"]) == 2, "Incomplete or mixed session")
    require(report["downloads"] == 2 and report["resets"] == 1
            and 0 < report["elapsed_s"] <= bound["plan"]["maximum_s"], "Session budget exceeded")
    prior = None
    for i, (start, saved) in enumerate(zip((report["installation"], report["reset"]), report["items"]), 1):
        check_start(bound, start, i, prior)
        recheck_item(folder / f"item-{i}", bound, start, saved)
        prior = saved
    require(report["recovery"]["boot"] == prior["boot"] + 1, "Release boot did not advance once")
    captured = sum(item["witness"]["capture_ms"] for item in report["items"])
    require(1000 * report["elapsed_s"] >= captured, "Elapsed time shorter than both captures")
    if bound["plan"]["profile"] in POWERED_PROFILES:
        from .powered import check_file, check_recovery
        check_recovery(report["recovery"], prior)
        check_file(folder / "release.json", report["recovery"])
    check_restore(bound, report["recovery"])


def replay_session(folder):
    """A complete parent and the original owner journal must agree. No restart or repair."""
    result = dict(source=SOURCE, authority="offline only", status="failed")
    try:
        report = json.loads((folder / "session.json").read_bytes())
        bound = report["grant"]
        original = hil_lookup(folder, bound["session"])
        require(original["state"] == "closed" and not original["close_requested"]
                and original["boot_id"] == bound["boot"] and original["request_digest"] == digest(bound)
                and digest(original["report"]) == digest(report), "Missing or changed session receipt")
        require([(r["id"], r["stage"], r["state"]) for r in original["requests"]] ==
                [("candidate-1", "candidate", "complete"), ("close", "restore", "complete")],
                "Wrong transfer history")
        first, last = original["requests"]
        if bound["plan"]["profile"] in POWERED_PROFILES:
            from .powered import check_timeline
            check_timeline(report, first, last)
        require(bound["started"] <= first["started_boottime_s"] <= first["completed_boottime_s"]
                <= last["started_boottime_s"] <= last["completed_boottime_s"] <= original["expires_at_boottime_s"],
                "Invalid transfer chronology")
        with closing(sqlite3.connect((folder / "sessions.sqlite").as_uri() + "?mode=ro", uri=True)) as db:
            transfers = db.execute("SELECT binding,receipt FROM requests WHERE session=? ORDER BY rowid",
                                   (bound["session"],)).fetchall()
            rows = db.execute("""SELECT step,heartbeat,deadline FROM simulated_work_v1
                WHERE session=? ORDER BY rowid""", (bound["session"],)).fetchall()
            require([r[0] for r in rows] == list(ORDER), "Incomplete work journal")
            if bound["plan"]["profile"] in POWERED_PROFILES:
                workers = db.execute("""SELECT parent,worker FROM simulated_work_v1
                    WHERE session=? ORDER BY rowid""", (bound["session"],)).fetchall()
                pid = workers[1][0]
                require(workers == [(pid, report["items"][0]["witness"]["worker"]), (pid, pid),
                                    (pid, report["items"][1]["witness"]["worker"])]
                        and all(pid != workers[i][1] for i in (0, 2)), "Worker identity changed")
            sequence = (report["items"][0], report["reset"], report["items"][1])
            previous = first["completed_boottime_s"]
            for (_, heartbeat, deadline), member in zip(rows, sequence):
                require(previous <= heartbeat <= last["started_boottime_s"] and heartbeat < deadline
                        <= original["expires_at_boottime_s"] - bound["plan"]["reserve_s"],
                        "Invalid work chronology or deadline")
                require(digest(receipt(db, member["claim"])) == digest(member), "Changed work receipt")
                previous = heartbeat
        for (key, record), expected, saved in zip(
                transfers, [bound["candidates"][0], RELEASE], [report["installation"], report["recovery"]],
                strict=True):
            require(key == digest(expected) and digest(json.loads(record)) == digest(saved),
                    "Changed transfer receipt")
        verify(folder, report)
        require(report["status"] == "passed", "Original session did not pass")
        result.update(status="passed", session=bound["session"], approval=digest(bound))
    except (OSError, sqlite3.Error, ValueError, RuntimeError, KeyError, IndexError,
            TypeError, AttributeError, AssertionError) as exc:
        result["error"] = str(exc)
    return result
