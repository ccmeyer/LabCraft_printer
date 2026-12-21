"""C01 and C02 rehearsals. Only synthetic records, no device or permission API."""

from hashlib import sha256
import json
from pathlib import Path
from uuid import UUID

from tools import hil_pilot_contract as contract
from tools import pressure_cadence_report as cadence, pressure_performance_log as perf
from .. import production_service as service
from . import batch_evidence, inhibited_evidence as inhibited, peaks, powered
from .batch import RELEASE, digest, require
from .inhibited_evidence import check_ambient, check_service, diagnostic_header

SOURCE = "synthetic-c01-c02-v1"
STAMP = "Jan  1 2000 00:00:00"
IMAGE = digest([SOURCE, "fixture only"])
MAX_BYTES = 2 * 1024 * 1024
AUTHORITY = "offline only"
PREPARATION = ("option reads", "install")


def preview():
    return dict(source=SOURCE, authority=AUTHORITY, admitted=False, candidate=None,
                sessions=[
                    dict(stage="C01", fixture="inhibited", selectors=["SAFE", 1054, 2210, 2090, 1049, "SAFE"],
                         starts=[0, 0], restore=True),
                    dict(stage="C02", fixture="open air", selectors=["SAFE", "2149 SAFE", "2149 FULL"],
                         starts=[10, 10], restore=True, requested_hz=20,
                         targets_psi=[1.0, 0.5], widths_us=[1300, 3000])],
                preparation=list(PREPARATION),
                recorder=3, application_resets=0, attempts_per_session=1)


def binding(campaign, index, baseline, previous):
    """One simulated authorization per stage. A clean C01 close precedes C02."""
    require(str(UUID(campaign)) == campaign, "Invalid rehearsal ID")
    plan = preview()["sessions"][index]
    if index:
        require(previous["stage"] == "C01" and previous["status"] == "passed"
                and previous["restoration"] == "passed" and previous["release"] == digest(baseline),
                "C02 requires a reviewed C01 restoration")
    session = digest([SOURCE, campaign, plan["stage"]])
    return dict(session=session, authority=AUTHORITY, plan=plan, operator="simulation",
                image=IMAGE, stamp=STAMP, recorder=3, baseline=digest(baseline),
                predecessor=digest(previous), review="simulated pass" if index else None, attempts=1,
                lease="exclusive", access="simulated only", application_resets=0)


def run_ids(bound):
    first = int(digest(bound)[:7], 16) + 1
    return list(range(first, first + len(bound["plan"]["selectors"]) + 1))


def authorize_step(bound, trial, step):
    """Check an exact, single-use synthetic operation before producing its observation."""
    require(digest(bound) == digest(trial["authorization"]) and "stop" not in trial,
            "Synthetic authorization changed or revoked")
    operations = [*PREPARATION, *bound["plan"]["selectors"]]
    sent = trial["operations"]
    index = len(sent)
    require(index < len(operations) and digest(sent + [step]) == digest(operations[:index + 1]),
            "Repeated, reordered or expanded request")
    if step == "install":
        check_before_install(bound, trial["installation"])
    sent.append(step)


def _safe_policy():
    policy = powered.safe_policy()
    policy["candidate"]["build_stamp"] = STAMP
    return policy


def released(raw):
    powered.check_collector(raw)
    contract.pilot_live_stamp(raw, batch_evidence.RELEASE_STAMP)
    require(type(raw["run_id"]) is int and 0 < raw["run_id"] < 2**32
            and raw["aborted"] is False and not any(raw.get(k) for k in
            ("startup_reset_report", "reset_report", "reset_capture", "operator_interactions")),
            "Interrupted release SAFE")
    proof = powered.sealed(raw)
    state = powered.sealed(dict(role="released", source_commit=contract.INHIBITED_TAG_COMMIT,
                                artifact_sha256=RELEASE[1], safe_evidence_sha256=proof["sha256"]))
    return inhibited.verify_baseline(dict(state=state["raw"], safe=proof["raw"]), state["sha256"])


def check_before_install(bound, install):
    contract.check_option_samples(install["option"])
    require(install["authorization"] == digest(bound) and install["previous"] == RELEASE[1]
            and install["reader_ready"] is True
            and install["target"] == "synthetic LC-001 USB 3-1"
            and install["option"]["binding"] == digest([bound, "before install", install["target"]])
            and install["exclusive"] is True, "Unbound installation or missing reader")


def check_entry(raw, baseline, run):
    powered.check_collector(raw, entry=True)
    entry = inhibited.verify_entry(dict(entry=powered.sealed(raw)), _safe_policy(), baseline, None)
    require(entry["run"] == run, "Wrong first SAFE")
    return entry


def _passive(work, entry, runs):
    cases = work["cases"]
    for case, run in zip(cases, runs[1:-1], strict=True):
        check_service(case, run)
    checks = service.analyze(cases)
    check_ambient(checks[1]["details"])
    witness = work["witness"]
    powered.check_collector(witness)
    end = inhibited.verify_safe(powered.sealed(witness), _safe_policy(), entry["history"], entry=False)
    require(end["run"] == runs[-1] and end["boot"] == entry["boot"], "Closing SAFE changed boot or run")
    return dict(service=[row["details"] for row in checks], witness=end["boot"])


def pressure_witnesses(rows, entry, stamp):
    """Check the same live witnesses before RESUME and during replay."""
    require([r["test_id"] for r in rows] == [1006, 1041] and all(r["pass"] is True for r in rows),
            "Missing pressure readiness evidence")
    raw = {"results": rows}
    build, crash = (row["metrics"] for row in rows[:2])
    contract.pilot_live_stamp(raw, stamp)
    inhibited._require_fields(build, dict(attended_2104=1, timer_2104=1, trace_2104=1, pr_qual=1,
                                          motion_2002=0, service_2019=1), "2104 capabilities")
    require(contract.safe_boot_count(raw) == entry["boot"]
            and rows[1]["name"] == "crash_record_retained_safe"
            and not {"home_2104", "h_port", "limit_2104", "l_port"} & build.keys(),
            "Wrong 2104 boot, image capability or workload")
    inhibited._require_fields(crash, dict(**entry["history"], reset="pin", pending=0, fault="none",
                                         wdg_late="none", wdg_ct=0, fault_ct=0), "2104 crash history")


def check_pressure(raw, entry, run, *, probe, stamp=STAMP):
    diagnostic_header(raw, run, "SAFE" if probe else "FULL", 3 if probe else 24)
    cadence.validate_attended_handshake(raw)
    rows = raw["results"]
    pressure_witnesses(rows[:2], entry, stamp)
    if probe:
        require([r["test_id"] for r in rows] == [1006, 1041, 2149]
                and all(r["pass"] is True for r in rows)
                and raw["summary"] == dict(total=3, passed=3, failed=0)
                and rows[-1]["name"] == "pressure_session_probe"
                and digest(rows[-1]["metrics"]) == digest(dict(selector=2149, actuated=0))
                and not raw.get("trace_frames_hex"), "Missing non-actuating 2149 probe")


def check_open_air(work, entry, runs, *, stamp=STAMP):
    probe, train = work["probe"], work["train"]
    check_pressure(probe, entry, runs[1], probe=True, stamp=stamp)
    require(work["confirmed"] == digest([entry, probe, runs[2], "one 2149 FULL"]),
            "FULL not bound to this SAFE probe")
    check_pressure(train, entry, runs[2], probe=False, stamp=stamp)
    require(train["results"][2]["name"] == "pressure_home"
            and train["results"][3]["name"] == cadence.TRACE_NAME[:32], "Wrong train result identity")
    cadence.verify_train(train, ordinal=1)
    trace = cadence.decode_export(train)
    require(trace["completed_timers"] == 20 and trace["recorded_channel"] == "refuel"
            and not {"automatic_home", "staged_limit"} & trace.keys(), "Unexpected pressure workload")
    return dict(completed_timers=20, samples=len(trace["samples"]), events=len(trace["events"]),
                trace_sha256=sha256(cadence.trace_bytes(trace)).hexdigest())


def reader_binding(bound, entry, work, data, diagnostics):
    fields = [bound, entry, work, sha256(data).hexdigest()]
    if bound["plan"]["stage"] == "C02":
        fields.append(sha256(diagnostics).hexdigest())
    return digest(fields)


def check_work(bound, trial, baseline):
    require(set(trial) - {"restoration", "recovery_stop"} ==
            {"authorization", "operations", "installation", "entry", "work", "reader"}
            and digest(trial["operations"]) == digest([*PREPARATION, *bound["plan"]["selectors"]]),
            "Extra, missing or reordered operation")
    check_before_install(bound, trial["installation"])
    require(trial["installation"]["readback"] == IMAGE, "Wrong candidate readback")
    runs = run_ids(bound)[:-1]
    entry = check_entry(trial["entry"], baseline, runs[0])
    active = bound["plan"]["stage"] == "C02"
    work = trial["work"]
    require(set(work) == ({"probe", "train", "confirmed"} if active else {"cases", "witness"}),
            "Wrong diagnostic sequence")
    details = (check_open_air if active else _passive)(work, entry, runs)
    reader = trial["reader"]
    data = reader["log"].encode("ascii")
    diagnostics = reader["diagnostics"].encode("ascii")
    # Only archived, offline rehearsals used a blank C02 stream and a
    # log-only binding. No live item or new simulation uses this format.
    legacy = (active and not diagnostics and
              reader["binding"] == digest([bound, entry, work, sha256(data).hexdigest()]))
    if active and not legacy:
        inhibited.check_c02_diagnostics(diagnostics)
    else:
        require(not diagnostics, "Unexpected rehearsal diagnostics")
    require((legacy or reader["binding"] == reader_binding(bound, entry, work, data, diagnostics))
            and reader["closed"] is True
            and type(reader["drain_ms"]) is int and reader["drain_ms"] >= contract.PERF_DRAIN_S * 1000
            and type(reader["elapsed_ms"]) is int and reader["drain_ms"] < reader["elapsed_ms"] <= 1000000,
            "Unbound, interrupted or expired recording")
    capture = perf.verify(data, runs, recorder_version=3, open_air=active, export_points=active)
    return check_capture(capture, runs, entry, reader, details, work, active)


def check_capture(capture, runs, entry, reader, details, work, active):
    """Use identical stack, span, pressure and peak checks for simulated and captured data."""
    sessions = capture["sessions"]
    require(sum(s["elapsed_ms"] for s in sessions) + reader["drain_ms"] <= reader["elapsed_ms"],
            "Recorder generations outlast reader")
    screen = peaks.screen_campaign(sessions, [work["train"]] if active else [])
    free = {}
    for session in sessions:
        for name, words in session["stack_words"].items():
            require(words * 4 >= peaks.STACK_WORDS[name], f"Insufficient free stack for {name}")
            free[name] = min(free.get(name, words), words)
    details.update(minimum_free_words=free, minimum_heap_bytes=min(s["minimum_heap_bytes"] for s in sessions),
                   sample_gaps_us=[[s["intervals"][k]["max_us"] for k in ("freshP", "freshR")] for s in sessions])
    if active:
        last = sessions[-1]
        require(screen["spans_us"][0] <= last["elapsed_ms"] * 1000 + 1000, "Train outlasts recording")
        details.update(span_us=screen["spans_us"][0])
        details.update(gaps={k: last["intervals"][k]["n"] for k in ("phase", "pulseP", "pulseR")},
                       peaks=last["peak_windows"], export=last["export"])
    if "vent_spike" in screen:
        details["vent_spike"] = screen["vent_spike"]
    return dict(boot=entry["boot"], runs=runs, generations=len(sessions), evidence=capture["sha256"],
                starts=[sum(s["starts"][i] for s in sessions) for i in (0, 1)],
                review=screen["review"], details=details)


def check_close(bound, trial, baseline):
    if "recovery_stop" in trial:
        raise ValueError(trial["recovery_stop"])
    close = trial["restoration"]
    expected = dict(access="released", protected="unchanged", processes=0, image=RELEASE[1])
    require(close["authorization"] == digest(bound) and close["readback"] == RELEASE[1]
            and digest(close["independent_status"]) == digest(expected)
            and close["safe"]["run_id"] == run_ids(bound)[-1], "Unverified release or final access")
    final = released(close["safe"])
    # Restoration is independently reviewable even when the candidate SAFE failed.
    require(final["history"] == baseline["history"] and final["boot"] > baseline["boot"],
            "Stale release or changed watchdog history")
    return final


def assess(bound, trial, baseline):
    result = dict(stage=bound["plan"]["stage"], status="failed", restoration="failed")
    try:
        require(digest(bound) == digest(trial["authorization"]), "Changed synthetic authorization")
        if "stop" in trial:
            raise ValueError(trial["stop"])
        result.update(check_work(bound, trial, baseline), work_digest=digest(trial["work"]))
        result["status"] = "review" if result["review"] else "passed"
    except perf.RejectedSamples as exc:
        result.update(error=str(exc), rejected_samples=exc.evidence)
    except Exception as exc:
        result["error"] = f"{type(exc).__name__}: {exc}"
    try:
        final = check_close(bound, trial, baseline)
        if "entry" in trial:
            require(final["boot"] > contract.safe_boot_count(trial["entry"]), "Release boot did not advance")
        result.update(restoration="passed", release=digest(trial["restoration"]["safe"]),
                      release_boot=final["boot"])
    except Exception as exc:
        result.update(status="failed", recovery_error=f"{type(exc).__name__}: {exc}")
    return result


def _unique(pairs):
    fields = dict(pairs)
    require(len(fields) == len(pairs), "Duplicate evidence key")
    return fields


def replay(folder):
    """Ignore derived reports. Recheck each independent closure before accepting a successor."""
    result = dict(source=SOURCE, authority=AUTHORITY, admitted=False, status="failed", stages=[])
    try:
        path = Path(folder) / "qualification.json"
        require(path.is_file() and not path.is_symlink(), "Missing recorded rehearsal")
        with path.open("rb") as stream:
            data = stream.read(MAX_BYTES + 1)
        require(len(data) <= MAX_BYTES, "Oversized rehearsal")
        doc = json.loads(data, object_pairs_hook=_unique)
        digest(doc)  # Reject non-finite values even in partial records.
        require(doc["source"] == SOURCE and digest(doc["plan"]) == digest(preview())
                and set(doc) == {"source", "plan", "campaign", "baseline", "trials"},
                "Wrong rehearsal source or plan")
        previous = None
        raw = doc["baseline"]
        trials = doc["trials"]
        require(type(trials) is list and 1 <= len(trials) <= 2, "Missing or repeated campaign")
        for index, trial in enumerate(trials):
            bound = binding(doc["campaign"], index, raw, previous)
            previous = assess(bound, trial, released(raw))
            result["stages"].append(previous)
            if previous["status"] != "passed":
                require(index == len(trials) - 1, "Unexpected work after a stop")
                result["status"] = previous["status"]
                return result
            raw = trial["restoration"]["safe"]
        require(len(trials) == 2, "Missing separate C02 campaign")
        result["status"] = "passed"
    except Exception as exc:
        result["error"] = f"{type(exc).__name__}: {exc}"
    return result
