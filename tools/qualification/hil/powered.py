"""Offline C03/C04 policy and independent replay. No live session or device API."""
import base64
from hashlib import sha256
import json

from tools import hil_pilot_contract as contract
from . import batch, inhibited_evidence as inhibited
from .batch import digest, require

STAMP = "Dec 20 2026 20:05:35"
PLANS = ("580a74f615e576beb1396fa7fde3c2207e64c97304b27213f2c017cda698f9d2",
         "d08b6c7ce082e6998cc5243d12750fa3ecedca08178c2b92aecc15ed4ed91ee6")
# Synthetic fixture channels. The current UART has no sensor conversion ID
# or physical valve feedback. A live implementation cannot invent either.
FIXTURE = "synthetic dry vacuum and open air, unchanged, no heads or reagent"


def configure(plan, profile):
    require(tuple(item["plan_sha256"] for item in plan["items"]) == PLANS
            and [len(item["stages"]) for item in plan["items"]] == [11, 6],
            "Unreviewed powered recipe")
    for item in plan["items"]:
        item["seconds"] = 600
    plan.update(profile=profile, analyzer=profile, admitted=False, fixture=FIXTURE,
                image=contract.POWERED_REVIEW_IMAGE, stamp=STAMP,
                reviewed_source="7d0bfafcf5f3e693c98cc3d7ec7cc3f209894c4f",
                install_s=390, reset_s=390, handoff_s=60, app_s=340, witness_s=170,
                observer_s=1000, ready_s=15, drain_s=contract.PERF_DRAIN_S,
                observations="simulated fixture and conversion counters required",
                expected_reset="pin", option="two matching WDG_SW=1 samples",
                observers=2, generations_per_boot=3, standalone=False)
    if profile == batch.POWERED_V2:
        require(contract.c02_image_ready(), "Changed C01/C02 recorder identity")
        plan.update(image=contract.C01_IMAGE, stamp=contract.C01_STAMP, recorder=4,
                    reviewed_source=contract.C01_SOURCE)
    return plan


def check_capture(plan, opened, now, needed):
    require(0 <= now - opened and now + needed <= opened + plan["observer_s"],
            "Observer lifetime cannot cover remaining work")


def file_digest(path):
    require(path.is_file() and not path.is_symlink() and 0 < path.stat().st_size <= 1048576,
            "Missing or oversized SAFE report")
    return sha256(path.read_bytes()).hexdigest()


def check_file(path, source):
    require(file_digest(path) == source["safe_sha256"]
            and digest(json.loads(path.read_bytes())) == digest(source["safe"]), "SAFE evidence changed")


def sealed(raw):
    data = json.dumps(raw, allow_nan=False, sort_keys=True).encode()
    return dict(raw=base64.b64encode(data).decode(), sha256=sha256(data).hexdigest())


def safe_policy(stamp=STAMP):
    # Reuse only the data validators. Never grant this image an inhibited plan.
    return dict(candidate=dict(build_stamp=stamp), reset=dict(expected="pin", expected_id=2),
                watchdog=dict(enabled=1, arm_result="armed", req_n=4, live_n=4, raw_sr=0,
                              sticky_ct=0, recovery_boot=0, late_task="none",
                              timeout_ms=4000, init_timeout_ms=20))


def check_install(bound, baseline, option):
    contract.check_option_samples(option)
    expected = dict(session=bound["session"], boot=bound["boot"], candidate=bound["plan"]["image"],
                    previous=batch.RELEASE[1], request="candidate-1", target=bound["plan"]["target"],
                    baseline=baseline["sha256"])
    require(digest(option["binding"]) == digest(expected), "Unbound option samples")
    return inhibited.verify_baseline(baseline["evidence"], baseline["sha256"])


def check_collector(raw, *, entry=False):
    """Keep the actual inner timeouts and the single plain SAFE exchange."""
    checks = raw["host_checks"]
    expected = ["hello_ack", "selftest_start_ack", "goodbye_ack", "goodbye_done",
                "selftest_progress_watchdog"]
    if entry:
        expected.insert(1, "passive_startup_status")
    require([c["name"] for c in checks] == expected and all(c["pass"] is True for c in checks),
            "Missing, extra or failed collector check")
    hello, start, ack, done, progress = [c["details"] for c in checks if c["name"] != "passive_startup_status"]
    limits = [r["timeout_ms"] for r in (hello, start, ack, done)] + [progress["effective_timeout_ms"]]
    require(limits == [8000, 2000, 2000, 5000, 120000] and
            [progress[k + "_timeout_ms"] for k in ("progress", "activity", "status_only")] == [30000, 120000, 10000]
            and all(r["run_id"] == raw["run_id"] for r in (hello, start, ack, done))
            and hello["retries_sent"] == 1 and hello["capabilities"] == 15
            and start["transport_mode"] == "queue_ack" and start["ack_result"] == "accepted"
            and start["observed_seq32"] == start["seq32"] == 1 and done["observed_seq32"] == raw["run_id"],
            "Changed SAFE timeouts or handshake")
    # One further second for the proposed idle observation. No startup or
    # cleanup cost is inferred from the in-memory collector's speed.
    return sum(limits) / 1000 + 1


def check_entry(bound, start, index, previous):
    check_collector(start["safe"], entry=True)
    if index == 1:
        baseline = check_install(bound, start["baseline"], start["option"])
    else:
        baseline = previous["witness"]["baseline"]
    entry = inhibited.verify_entry({"entry": sealed(start["safe"])}, safe_policy(bound["plan"]["stamp"]),
                                   baseline, previous)
    require(entry["boot"] == start["boot"] and start["baseline_summary"] == baseline
            and entry["run"] == start["safe"]["run_id"], "Wrong powered entry")
    idle, = [c for c in start["safe"]["host_checks"] if c["name"] == "passive_startup_status"]
    require(digest(idle) == digest(start["idle"]), "Mismatched first SAFE status")
    t = start["reader"]
    require(t["id"] == start["observer"] and t["session"] == bound["session"]
            and type(t["pid"]) is int and t["pid"] > 0 and t["exclusive"] is True
            and bound["started"] <= t["opened"] <= t["ready"] <= t["entry"]
            and t["ready"] - t["opened"] < bound["plan"]["ready_s"]
            and t["entry"] - t["opened"] <= bound["plan"]["install_s"], "Reader or setup expired")
    check_capture(bound["plan"], t["opened"], t["entry"], bound["plan"]["items"][index - 1]["seconds"])
    if index == 2:
        old = previous["witness"]
        require(t["pid"] != old["reader"]["pid"] and t["opened"] >= old["closed"]
                and old["closed"] <= start["pulse"] <= old["closed"] + bound["plan"]["handoff_s"]
                and t["ready"] <= start["pulse"] <= t["entry"], "Invalid reset handoff")
        check_clearance(start["clearance"], previous, start["pulse"], previous["boot"])


def _pair(values, label):
    require(type(values) is list and len(values) == 2 and all(type(n) is int for n in values),
            f"Missing two channels for {label}")
    return values


def ambient(values):
    require(all(abs(n - 1638) <= 44 for n in _pair(values, "pressure")), "Nonambient pressure")


def check_window(window, run, boot, index):
    """Require fresh interleaved idle evidence in the new HELLO, before closing SAFE."""
    require(window["run"] == run and window["boot"] == boot and len(window["frames"]) == 6,
            "Missing or foreign post-vent window")
    positions = None
    last = None
    at = window["hello"]
    for i, frame in enumerate(window["frames"]):
        data = bytes.fromhex(frame["payload"])
        kind = contract.passive_status_chunk(data)
        require(kind == ("queue", "position")[i % 2] and 0 < frame["at"] - at <= .085,
                "Missing or delayed post-vent status")
        at = frame["at"]
        fields = {}
        offset = 1
        for key, size in contract._PASSIVE_STATUS[kind]:
            offset += 2
            fields[key] = int.from_bytes(data[offset:offset+size], "little")
            offset += size
        if kind == "queue":
            ambient([fields[0x12], fields[0x13]])
            require(fields[0x30] == (0 if index == 1 else 200) and fields[0x31] == 0,
                    "Wrong completed or remaining pairs after shutdown")
            # Values sampled by a separate simulated instrument at each frame.
            counts = _pair(frame["conversions"], "conversion IDs")
            ages = _pair(frame["ages_us"], "sample ages")
            require(all(0 < c < 2**32 for c in counts) and all(0 <= age <= 20000 for age in ages)
                    and (last is None or all(a > b for a, b in zip(counts, last))),
                    "Stale pressure conversions")
            last = counts
        else:
            current = (fields[0x23], fields[0x24])
            require(not fields[0x40] and not fields[0x41] and (positions is None or positions == current),
                    "Active or moving regulator")
            positions = current
    require(at <= window["start"] < window["hello"] + 1, "Late post-vent observation")
    return last


def check_clearance(observation, prior, now, boot):
    """Fresh independent fixture observation immediately before a simulated transfer."""
    require(observation["boot"] == boot and observation["predecessor"] == digest(prior)
            and observation["fixture"] == FIXTURE
            and observation["source"] == "simulated independent monitor"
            and observation["clear"] is True and observation["standstill"] is True
            and observation["valves_closed"] is True and observation["switches_released"] is True
            and observation["drives_idle"] is True and observation["work_pending"] is False
            and observation["fault"] is False and 0 <= now - observation["at"] <= .020,
            "Unsafe or stale fixture observation")
    ambient(observation["pressure"])
    if prior and "witness" in prior:
        witness = prior["witness"]
        last = witness["window"]["frames"][-2]["conversions"]
        require(observation["at"] >= witness["closed"] and
                all(a > b for a, b in zip(_pair(observation["conversions"], "conversion IDs"), last)),
                "Clearance predates closing SAFE")


def check_witness(bound, start, witness, index, sessions):
    plan = bound["plan"]
    baseline = start["baseline_summary"]
    require(check_collector(witness["safe"]) <= plan["witness_s"], "Closing SAFE cannot fit")
    finish = inhibited.verify_safe(sealed(witness["safe"]), safe_policy(plan["stamp"]),
                                   baseline["history"], entry=False)
    require(type(witness["worker"]) is int and witness["worker"] > 0
            and finish["boot"] == start["boot"] and witness["baseline"] == baseline
            and witness["reader"] == start["reader"] and witness["operator"] == "simulation"
            and witness["observation"] == "simulated clear", "Wrong closing witness")
    window = witness["window"]
    check_window(window, finish["run"], finish["boot"], index)
    require(sessions[2]["sent"] == [3, 3] and all(s["starts"] == [0, 0] for s in sessions[::2])
            and all(sessions[2]["intervals"][k]["n"] >= 3 for k in ("freshP", "freshR")),
            "Recorder missing post-vent coverage")
    reader = start["reader"]
    t0, end = reader["opened"], witness["closed"]
    require(reader["entry"] <= witness["app_started"] <= witness["app_closed"]
            and witness["app_closed"] - witness["app_started"] <= plan["app_s"]
            and witness["app_closed"] + plan["drain_s"] <= witness["witness_started"] <= window["hello"]
            and window["start"] <= witness["safe_closed"] <= witness["witness_started"] + plan["witness_s"]
            and witness["safe_closed"] + plan["drain_s"] <= end
            and end <= witness["app_started"] + plan["items"][index - 1]["seconds"]
            and witness["capture_ms"] == int((end - t0) * 1000)
            and witness["drain_ms"] == int((end - witness["safe_closed"]) * 1000),
            "Overrun or missing recorder drain")
    check_capture(plan, t0, end, 0)


def check_recovery(result, prior):
    check_collector(result["safe"])
    require(result["independent_status"] == dict(image=batch.RELEASE[1], access="released",
                                                processes=0, protected="unchanged"),
            "Unverified independent final status")
    check_clearance(result["clearance"], prior, result["restore_started"], result["boot"] - 1)


def check_timeline(report, first, last):
    a, b = report["items"]
    bound = report["grant"]
    end = bound["started"] + bound["plan"]["maximum_s"]
    for stage, at in (("install", first["started_boottime_s"]),
                      ("item-1", a["witness"]["app_started"]),
                      ("handoff", a["witness"]["closed"]),
                      ("reset-only", report["reset"]["pulse"]),
                      ("item-2", b["witness"]["app_started"])):
        require(at + batch.reserve(bound, stage) <= end - batch.RECOVERY, "Missing recovery reserve")
    require(report["installation"]["reader"]["ready"] <= first["started_boottime_s"]
            <= report["installation"]["reader"]["entry"] <= first["completed_boottime_s"]
            <= a["witness"]["app_started"] and b["witness"]["closed"] <= last["started_boottime_s"]
            <= report["recovery"]["restore_started"] <= last["completed_boottime_s"]
            and last["completed_boottime_s"] <= report["recovery"]["restore_started"] + batch.RESTORE
            and last["completed_boottime_s"] <= bound["started"] + report["elapsed_s"],
            "Unbound observer or restoration chronology")
