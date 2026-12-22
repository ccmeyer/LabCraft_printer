"""Read-only analysis of the six Pressure v5 workloads. No launch or permit API."""
from hashlib import sha256
import json
import math
import subprocess
from pathlib import Path

from tools import hil_pilot_contract as contract, pressure_performance_log as perf
from .. import app_pressure_report as app, production_service as service
from . import attended, cases, dry, dry_checks, dry_exit, exit_evidence as v5
from . import inhibited_evidence as proof, peaks, powered, qualification, replay
from .batch import digest, require

ROOT = Path(__file__).resolve().parents[3]
IMAGE = ROOT / "firmware/artifacts/pressure/LabCraft_firmware_pressure.bin"
SCOPES = {"C03": "c03", "C04": "c04", "D01+D02": "d12"}


def local_image():
    """Read only the standard local Pressure output paired with the 9E source."""
    def git(*args):
        try:
            result = subprocess.run(["git", *args], cwd=ROOT, capture_output=True, timeout=30)
        except subprocess.TimeoutExpired as exc:
            raise ValueError("Source verification timed out") from exc
        require(result.returncode == 0, "Cannot verify HIL-9E source and ancestry")
        return result.stdout

    source = contract.EXIT_REVIEW_SOURCE
    git("merge-base", "--is-ancestor", source, "HEAD")
    paths = ("--", "firmware", "FreeRTOS-interface", ":(exclude)firmware/artifacts/LabCraft_firmware.bin")
    require(not git("diff", "--name-only", source, *paths)
            and not git("ls-files", "--others", "--exclude-standard", *paths),
            "Changed firmware or application since HIL-9E")
    return IMAGE.read_bytes()


def _trial(case):
    return attended.monitored(contract.APP_CASES[SCOPES[case]])


def preview(image):
    """Derive recipes from the same reviewed plans used by the case checks."""
    v5.check_image(image)
    batch = []
    for i, case in enumerate(v5.ORDER):
        row = dict(case=case, admitted=False, generations=6 if case == "C01" else 3,
                   after=v5.ORDER[i-1] if i else None, exit_sequence=v5.EXIT.get(case, (None,))[0],
                   pairs={"C02": 10, "C04": app.PAIRS}.get(case, 0))
        if case == "C01":
            row.update(fixture="motor power inhibited", checks=list(service.CASES))
        elif case == "C02":
            row.update(fixture="open air", checks=["idle SAFE", "2149 SAFE", "2149 FULL"])
        elif case == "D03":
            plan = dry.plan(case)
            row.update(fixture=plan.fixture, commands=plan.preview()["commands"], plan_sha256=dry.plan_digest(plan),
                       hold_s=next(s.hold_s for s in plan.stages if s.expected.name == "vacuum"),
                       pending=["Recovery adapter", "fixture and dwell review", "independent observations"])
        else:
            trial = _trial(case)
            row.update(fixture=trial.plan.fixture, commands=trial.plan.preview()["commands"], hil=trial.identity())
        batch.append(row)
    return dict(mode="offline", source=contract.EXIT_REVIEW_SOURCE, image=v5.BUILD[0], stamp=v5.BUILD[1],
                recorder=5, admitted=False, cases=batch)


def _close(item, policy, start):
    finish = proof.verify_safe(item["witness"], policy, start["history"], entry=False)
    require((finish["boot"], finish["recovery_boot"]) == (start["boot"], start["recovery_boot"]),
            "Different closing SAFE boot")
    return finish["run"]


# Maximum relative rate correction for LC-001 C03/C04 cross-clock comparisons.
# A comparison policy, not a claim about oscillator accuracy.
MAX_RATE_ERROR = 0.0125


def _app_clock(events, middle, case):
    """Find one HELLO origin and one rate for both shutdown and EXIT."""
    shutdown = middle["shutdown"]
    opened = (shutdown["ports"][0]["open_us"] - shutdown["origin_us"]) & v5.MASK
    closed = (shutdown["ports"][1]["close_us"] - shutdown["origin_us"]) & v5.MASK
    bye, = [e for e in events if e["kind"] == "tx_GOODBYE"]
    require(events[0]["kind"] == "tx_HELLO" and events[1]["kind"] == "HELLO_ACK"
            and events[-1]["kind"] == "BYE_DONE", "Missing app clock boundary")
    record = middle["vacuum_exit"]
    if record:
        tx, = [e for e in events if e["kind"] == "tx" and e["seq"] == record["sequence"]]
        retired = next((e for e in events if e["kind"] == "status"
                        and e["Last_retired"] == record["sequence"]), None)
        require(retired, "Missing EXIT retirement")

    def window(rate):
        # Convert only recorder offsets to host ns. Keep the original 2 ms
        # uncertainty and require the same origin for every comparison.
        lo = max(events[0]["at_ns"], bye["at_ns"] - round(opened * 1000 / rate) - 2_000_000)
        hi = min(events[1]["at_ns"], events[-1]["at_ns"] - round(closed * 1000 / rate) + 2_000_000)
        if record:
            end = record["request_ms"] + record["published_ms"]
            lo = max(lo, tx["at_ns"] - round(record["request_ms"] * 1e6 / rate) - 2_000_000)
            hi = min(hi, retired["at_ns"] - round(end * 1e6 / rate) + 2_000_000)
        return lo, hi

    rate = 1.0
    lo, hi = window(rate)
    if lo > hi and case in ("C03", "C04"):
        # Independently estimate the rate from the same first-to-last status
        # span. Never fit it to a late vent, pressure reading or retirement.
        status = [e["at_ns"] for e in events if e["kind"] == "status"]
        gaps = middle["intervals"]["statusGap"]
        require(len(status) == gaps["n"] + 1 and len(status) >= 2, "Unmatched status clock inventory")
        host_ns = status[-1] - status[0]
        require(host_ns >= 10_000_000_000, "Insufficient status span for clock comparison")
        # The firmware exports the truncated integer mean in microseconds.
        rate = gaps["n"] * (gaps["mean_us"] + 0.5) * 1000 / host_ns
        require(abs(rate - 1) <= MAX_RATE_ERROR, "App and recorder clock rates disagree")
        lo, hi = window(rate)
    require(lo <= hi, "App and recorder shutdown or EXIT clocks disagree")
    return rate, lo, hi


def _restore(events, case, record, clock):
    """Check causality across clocks without treating a host ACK as an MCU timestamp."""
    rows = [e for e in events if e["case"] == "restore"]
    tx, = [e for e in rows if e["kind"] == "tx" and e["command"][0] == "REFUEL_VACUUM_EXIT"]
    seq = record["sequence"]
    require(tx["seq"] == seq and tx["command"] == ["REFUEL_VACUUM_EXIT", record["restored"], 0, 0],
            "Wrong EXIT sequence or restored target")
    if case == "D03":
        dry_exit.check_order(rows, seq)
        require(all(e["Refuel_width"] == 3000 for e in events
                    if "cmd_depth" in e and e["case"] in ("enable-both", "vacuum", "restore", "stop")),
                "Saved width changed during direct recovery")
    rate, origin_min, origin_max = clock
    # The 85 ms status observation budget is on the Pi, not the MCU.
    request = record["request_ms"]
    def latest(offset):
        return origin_max + round((request + offset) * 1e6 / rate) + 2_000_000 + 85_000_000

    earliest_switch = origin_min + round((request + record["switch_ms"]) * 1e6 / rate) - 2_000_000
    motion = record["motion"]
    previous = motion["from_steps"]
    moved = endpoint = False
    running = set()
    for e in rows:
        if e["kind"] != "status":
            continue
        current, completed = e["Current_command"], e["Last_completed"]
        require(completed == e["Last_retired"] and current <= seq and completed <= current,
                "Inconsistent EXIT progress")
        if "cmd_depth" in e:
            expected = (record["prior"] if current != seq else
                        record["restored"] if completed == seq else app.AMBIENT)
            require(e["Tar_refuel"] == expected and e["Tar_print"] == app.PRESET,
                    "Premature restore or peer change")
        if current != seq or completed == seq:
            continue
        require(e["at_ns"] >= tx["at_ns"] and completed == seq - 1 and e["Last_accepted"] == seq,
                "Premature or mismatched EXIT")
        pressure = "cmd_depth" in e
        running.add(pressure)
        require(e["at_ns"] <= latest(record["published_ms"]),
                "Status reports EXIT running after recorded publication")
        if pressure:
            continue
        require(e["print_active"] == 1, "Inactive print peer during refuel reset")
        if not e["refuel_active"]:
            require(e["at_ns"] >= earliest_switch
                    and 500 <= e["R"] <= previous, "Unexpected reset timing or travel")
            if e["at_ns"] > latest(motion["terminal_ms"]):
                require(e["R"] == 500, "Wrong observed settling position")
                endpoint = True
            moved |= e["R"] < previous
            previous = e["R"]
        else:
            require(e["at_ns"] <= latest(record["switch_ms"]),
                    "Unexpected regulation during monitored reset")
    require(moved and endpoint, "Missing reset travel or settled position before retirement")
    require(running == {True, False}, "No independent EXIT activity on both status streams")


def _direct_check(run):
    require(run.perf.starts == (0, 0) and run.stage("restore").command_sequences == (8, 9),
            "Wrong direct restore or unexpected dispense")


def _application(case, events, measured, drain):
    if case == "D03":
        plan = dry.plan(case)
        spec = cases.Case(case, plan.fixture, dry.plan, _direct_check)
        checks = app._analyze_steps(events, None, tuple(stage.expected for stage in plan.stages))
        vacuum = next(stage for stage in plan.stages if stage.expected.name == "vacuum")
        dwell = dry_checks.measured_hold(vacuum, [e for e in events if e["case"] == "vacuum"], 7)
    else:
        trial = _trial(case)
        spec, plan, checks = trial.case, trial.plan, trial.confirm(events)
    result = assess_app_capture(case, events, measured, drain, spec, plan, checks)
    if case == "D03":
        result.update(dwell=dwell, pending="Fixture, physical response and independent travel evidence")
    return result


def assess_app_capture(case, events, measured, drain, spec, plan, checks):
    """Match a decoded v5 capture to the verified app stream in both replay and qualification."""
    result = replay.assess(spec, plan, events, checks, measured, synthetic=False, drain_s=drain)
    require(result["status"] != "failed", result.get("error", "App assessment failed"))
    clock = _app_clock(events, measured["sessions"][1], case)
    result["mcu_per_host"] = clock[0]
    if case in v5.EXIT:
        record = measured["sessions"][1]["vacuum_exit"]
        _restore(events, case, record, clock)
        result["exit"] = record
    return result


def assess(image, case, baseline, item, work):
    """Assess saved observations. The caller owns custody, restoration and approval checks."""
    require(__debug__ and case in v5.ORDER, "Unknown case or disabled checks")
    fields = {"entry", "observer", "started", "drain_s"}
    if case != "C02":
        fields.add("witness")
    require(set(item) == fields and set(baseline) == {"evidence", "sha256"}, "Mixed evidence envelope")
    v5.check_image(image)
    policy = powered.safe_policy(v5.BUILD[1])
    released = proof.verify_baseline(baseline["evidence"], baseline["sha256"])
    start = proof.verify_entry(item, policy, released, None)
    profile = contract.C02_SUITE if case == "C02" else SCOPES.get(case, case.lower())
    observer, data = proof.verify_observer(item, profile=profile)
    drain = item["drain_s"]
    require(type(drain) in (int, float) and math.isfinite(drain) and drain >= contract.PERF_DRAIN_S,
            "Missing observer drain")
    require(all(type(t) in (float, int) and math.isfinite(t) and t >= 0
                for t in (item["started"], observer["started"], observer["ready"], observer["closed"])),
            "Invalid observation clock")
    elapsed = (observer["closed"] - item["started"]) * 1000
    runs = [start["run"]]
    session = None
    if case == "C02":
        require(set(work) == {"probe", "train", "confirmed", "trace_sha256"} and "witness" not in item,
                "Unexpected short train evidence")
        runs.extend([work["probe"]["run_id"], work["train"]["run_id"]])
        details = qualification.check_open_air(work, start, runs, stamp=v5.BUILD[1])
        require(details["trace_sha256"] == work["trace_sha256"], "Wrong trace digest")
    else:
        finish = _close(item, policy, start)
        if case == "C01":
            require(set(work) == {"cases"}, "Unexpected passive workload")
            checks = service.analyze(work["cases"])
            proof.check_ambient(checks[1]["details"])
            for result, check in zip(work["cases"], checks, strict=True):
                runs.append(check["details"]["run_id"])
                proof.check_service(result, runs[-1])
            details = dict(service=checks)
        else:
            require(set(work) == {"events"}, "Mixed application evidence")
            events = work["events"]
            runs.append(events[0]["seq"])
            if case in v5.EXIT:
                session = events[0]["session"]
        runs.append(finish)

    def screen(capture):
        rows = capture["sessions"]
        require(sum(r["elapsed_ms"] for r in rows) + drain * 1000 <= elapsed, "Capture exceeds observer lifetime")
        if case in ("C01", "C02"):
            reader = dict(drain_ms=drain * 1000, elapsed_ms=elapsed)
            result = qualification.check_capture(capture, runs, start, reader, details, work, case == "C02")
            expected = 10 if case == "C02" else 0
            require(result["starts"] == [expected, expected], "Wrong valve count")
            result["recorder"] = peaks.recorder_costs(capture, len(data), drain)
            return result
        capture["capture_bytes"] = len(data)
        return _application(case, events, capture, drain)

    try:
        capture = v5.review(data, image=image, case=case, boot=start["boot"], runs=runs, regulator_session=session)
    except perf.RejectedSamples as exc:
        if case != "C02":
            raise
        # As for v4, only the complete, trace-matched short run can classify a vent rebound.
        result = screen(dict(sessions=exc.summaries, sha256=exc.evidence["sha256"]))
        if "vent_spike" not in result["details"]:
            raise
        result["original_rejection"] = exc.evidence
    else:
        result = screen(capture)
    return dict(status="review", admitted=False, physical_qualification=False, case=case, boot=start["boot"],
                source=contract.EXIT_REVIEW_SOURCE, image=v5.BUILD[0], runs=runs, sha256=sha256(data).hexdigest(),
                inputs=digest([baseline, item, work]), assessment=result)


def read(folder, image, case):
    raw = json.loads((folder / "observations.json").read_bytes(), object_pairs_hook=qualification._unique)
    require(type(raw) is dict, "Missing observations")
    require(set(raw) == {"case", "baseline", "item", "work"} and raw["case"] == case, "Wrong evidence scope")
    return assess(image, case, raw["baseline"], raw["item"], raw["work"])
