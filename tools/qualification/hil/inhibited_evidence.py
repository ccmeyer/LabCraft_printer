"""Read-only validation shared by the Pi handoff and Windows replay."""
import base64
from datetime import datetime
import hashlib
import json
import math
import re
from uuid import UUID, uuid5

from tools import firmware_safe_hil, hil_pilot_contract as contract, pressure_performance_log as perf
from .. import production_service as service
from . import batch, peaks
from .batch import digest, require


def unseal(encoded, expected):
    raw = base64.b64decode(encoded, validate=True)
    require(hashlib.sha256(raw).hexdigest() == expected, "Evidence digest changed")
    return json.loads(raw)


def _require_fields(metrics, expected, label):
    # Never let JSON bools or floats satisfy an integer evidence field.
    require(isinstance(metrics, dict), f"Missing {label}")
    wrong = [key for key, value in expected.items()
             if type(metrics.get(key)) is not type(value) or metrics[key] != value]
    require(not wrong, f"Invalid {label} fields {', '.join(wrong)}")


def _history(crash):
    """1041 reports retained history, including events from older images."""
    require(isinstance(crash, dict) and all(type(crash.get(k)) is int for k in ("sticky", "sticky_ct", "raw_sr"))
            and 0 <= crash["sticky_ct"] <= 0xffffffff and 0 <= crash["raw_sr"] <= 3
            and crash["sticky"] == int(crash["sticky_ct"] > 0)
            and (crash["sticky"] or crash["raw_sr"] == 0), "Invalid retained watchdog history")
    return {key: crash[key] for key in ("sticky", "sticky_ct", "raw_sr")}


def _release_records(evidence, expected_state):
    """Follow a released state digest to its SAFE bytes.

    Replay never opens a path supplied by the other host. The release has its
    own SAFE contract and may have armed in recovery with nonzero status.
    """
    require(isinstance(evidence, dict) and set(evidence) == {"state", "safe"}
            and all(isinstance(value, str) for value in evidence.values()), "Missing release baseline evidence")
    state = unseal(evidence["state"], expected_state)
    require(state["role"] == "released" and state["source_commit"] == contract.INHIBITED_TAG_COMMIT
            and state["artifact_sha256"] == contract.INHIBITED_RELEASE, "Wrong inhibited release baseline")
    raw = unseal(evidence["safe"], state["safe_evidence_sha256"])
    firmware_safe_hil.validate_safe_report(raw)
    boot = contract.safe_boot_count(raw)
    crash, = (r["metrics"] for r in raw["results"] if r["test_id"] == 1041)
    history = _history(crash)
    startup = raw.get("startup_reset_report")
    if startup is not None:
        _require_fields(startup, dict(boot_count=boot, watchdog_sticky_count=history["sticky_ct"],
                                      watchdog_raw_sr=history["raw_sr"]), "release watchdog history")
    return state, raw, dict(boot=boot, history=history)


def verify_baseline(evidence, expected_state):
    _, _, baseline = _release_records(evidence, expected_state)
    return baseline


def verify_safe(data, plan, history, *, entry):
    raw = unseal(data["raw"], data["sha256"])
    firmware_safe_hil.validate_safe_report(raw)
    run = raw["run_id"]
    checks = raw["host_checks"]
    require(type(run) is int and 0 < run < 2**32 and raw["aborted"] is False
            and not any(raw.get(k) for k in ("reset_report", "reset_capture",
                                              "operator_interactions"))
            and all(c["pass"] is True for c in checks), "Interrupted SAFE")
    for key in ("hello_ack", "goodbye_ack", "goodbye_done"):
        ack, = (c["details"] for c in checks if c["name"] == key)
        require(ack["run_id"] == run, "Uncorrelated SAFE handshake")
    idle = [c for c in checks if c["name"] == "passive_startup_status"]
    if entry:
        status, = idle
        contract.verify_passive_startup(status, run)
    else:
        require(not idle, "Witness cannot substitute for idle startup")
    contract.pilot_live_stamp(raw, plan["candidate"]["build_stamp"])
    boot = contract.safe_boot_count(raw)
    startup = raw.get("startup_reset_report")
    # Both the updater's final pulse and the inter-suite pulse reset by pin.
    # A software boot after either is a stop, even when SAFE itself passed.
    cause = plan["reset"]["expected"]
    watchdog, = (r for r in raw["results"] if r["test_id"] == 1042)
    require(watchdog["name"] == "watchdog_supervisor_safe" and watchdog["pass"] is True,
            "Missing current watchdog evidence (1042)")
    _require_fields(watchdog.get("metrics"), plan["watchdog"], "current watchdog (1042)")
    crash, = (r["metrics"] for r in raw["results"] if r["test_id"] == 1041)
    _require_fields(crash, dict(reset=cause, pending=0, fault="none", wdg_late="none", wdg_ct=0, fault_ct=0),
                    "retained crash record (1041)")
    require(_history(crash) == history, "Retained watchdog history changed since released SAFE")
    if entry:
        # The only retained flags allowed here are VALID and the historical
        # WDT_ARM_STICKY bit. A recovery request must never remain pending.
        expected = dict(boot_count=boot, reset_seq32=run, reset_cause=plan["reset"]["expected_id"],
                        reset_flags=1 | (history["sticky"] << 2), recovery_boot=plan["watchdog"]["recovery_boot"],
                        watchdog_sticky_count=history["sticky_ct"], watchdog_raw_sr=history["raw_sr"],
                        fault_count=0, watchdog_count=0, last_fault=0, active_command=0, watchdog_late_task=0)
        _require_fields(startup, expected, "startup reset report")
    else:
        require(startup is None, "Unexpected restart during passive service")
    return dict(boot=boot, run=run, cause=cause, recovery_boot=watchdog["metrics"]["recovery_boot"],
                history=history, sha256=data["sha256"])


def verify_entry(item, plan, baseline, prior):
    start = verify_safe(item["entry"], plan, baseline["history"], entry=True)
    if prior is None:
        require(baseline["boot"] < start["boot"] < 0xffffffff, "Stale or wrapped installation boot")
    else:
        require(start["boot"] == prior["boot"] + 1 and start["run"] not in prior["runs"],
                "Missing, stale or skipped reset witness")
    return start


def claim(parent, step, prior, boot):
    return dict(session=parent["session"], request=str(uuid5(UUID(parent["session"]), step)),
                step=step, boot=boot, predecessor=digest(prior), approval=digest(parent))


def diagnostic_header(raw, run, profile, count):
    require(type(raw["run_id"]) is int and raw["run_id"] == run and raw["profile"] == profile
            and raw["aborted"] is False and not any(raw.get(k) for k in
            ("startup_reset_report", "reset_report", "reset_capture", "operator_interactions")),
            "Wrong diagnostic run, unexpected reset or intervention")
    rows = raw["results"]
    require(len(rows) == count and all(type(r["test_id"]) is int for r in rows)
            and all(type(v) is int for v in raw["summary"].values()), "Malformed diagnostic inventory")
    for key in ("hello_ack", "selftest_start_ack", "goodbye_ack", "goodbye_done"):
        ack, = (c["details"] for c in raw["host_checks"] if c["name"] == key)
        require(type(ack["run_id"]) is int and ack["run_id"] == run, "Uncorrelated diagnostic handshake")
        if key == "selftest_start_ack":
            require(ack["ack_result"] == "accepted" and type(ack["seq32"]) is int
                    and type(ack["observed_seq32"]) is int and ack["seq32"] == ack["observed_seq32"] == 1,
                    "Rejected or uncorrelated START")


def check_ambient(metrics):
    require(all(abs(metrics["raw" + i] - 1638) <= 44 for i in "01"), "Ambient pressure outside tolerance")


def check_service(case, run):
    diagnostic_header(case["raw"], run, "SAFE", 1)
    require(type(case["exit_code"]) is int and not case["raw"].get("trace_frames_hex"),
            "Invalid service exit code or unexpected trace")


# The two homes run asynchronously. Diagnostics.cpp then starts refuel
# before print. Compare whole routed lines, including the final newline.
_C02_HOMES = {
    (f"LC-DIAG [Home {axis}] lim pin={pin} activeHigh=1 initial_raw=released "
     "initial_stable=released stable_cycles=0 timebase=1").encode("ascii")
    for axis, pin in ((3, 2048), (4, 4096))
}
_C02_START = re.compile(rb"LC-DIAG \[PReg\] START port=([01]) handle=0x([0-9a-f]{8})")


def check_c02_diagnostics(data):
    """Accept only the four healthy startup records of the pinned LC-001 fixture."""
    lines = data.split(b"\n", 4)
    require(len(lines) == 5 and lines[-1] == b"", "Incomplete or extra C02 diagnostics")
    require(set(lines[:2]) == _C02_HOMES, "Unexpected C02 home diagnostics")
    _check_starts(lines[2:4], (b"1", b"0"))


def _check_starts(lines, ports):
    handles = set()
    for port, line in zip(ports, lines, strict=True):
        match = _C02_START.fullmatch(line)
        require(match and match[1] == port, "Unexpected C02 regulator startup")
        # F446 SRAM is 128 KiB. FreeRTOS task handles are distinct and
        # portBYTE_ALIGNMENT is 8. Their actual addresses can vary.
        handle = int(match[2], 16)
        require(0x20000000 <= handle < 0x20020000 and handle % 8 == 0 and handle not in handles,
                "Invalid C02 regulator handle")
        handles.add(handle)


def check_app_diagnostics(data, scope):
    """Check ordered app starts and any case-specific home, restart or vacuum records."""
    lines = data.split(b"\n")
    if scope == "d12":
        require(len(lines) == 9 and lines[-1] == b"" and set(lines[:2]) == set(lines[2:4]) == _C02_HOMES
                and lines[4:6] == lines[6:8], "Expected two dual homes and one matching regulator restart")
        _check_starts(lines[4:6], (b"0", b"1"))
        return
    count = {"c03": 12, "d03": 10}.get(scope, 5)
    require(len(lines) == count and lines[-1] == b"", "Incomplete app diagnostics")
    home_a, home_b, start_p, start_r = lines[:4]
    require({home_a, home_b} == _C02_HOMES, "Unexpected app home diagnostics")
    _check_starts((start_p, start_r), (b"0", b"1"))
    if scope in ("c03", "d03"):
        home_r, = (line for line in _C02_HOMES if line.startswith(b"LC-DIAG [Home 4]"))
        restart = [start_p, start_r] if scope == "c03" else []
        require(lines[4:-1] == [*restart, home_r, start_r,
                               b"LC-DIAG [PReg] Vacuum mode active target=764 prep=20000",
                               start_r, b"LC-DIAG [PReg] Vacuum mode exited restore=2075"],
                "Unexpected C03 restart or vacuum diagnostics" if scope == "c03" else "Unexpected D03 diagnostics")


# D04 includes one installation, the Water route, a closing SAFE and
# recorder drain. The observer never extends the owner's work deadline.
WATER_OBSERVER_S = contract.D04_OBSERVER_S


def check_water_diagnostics(data):
    """Stepper.cpp homes Z, then X/Y, then P/R. Resume restarts the same tasks."""
    axes = [(f"LC-DIAG [Home {i}] lim pin={pin} activeHigh=1 initial_raw=released "
             "initial_stable=released stable_cycles=0 timebase=1").encode("ascii")
            for i, pin in enumerate((64, 512, 1024))]
    lines = data.split(b"\n")
    require(len(lines) == 10 and not lines[-1] and lines[0] == axes[2]
            and set(lines[1:3]) == set(axes[:2]) and set(lines[3:5]) == _C02_HOMES
            and lines[5:7] == lines[7:9], "Unexpected Water homes or regulator restart")
    _check_starts(lines[5:7], (b"0", b"1"))


def verify_observer(item, *, profile=None):
    observer = item["observer"]
    data = base64.b64decode(observer["log"], validate=True)
    diagnostics = base64.b64decode(observer["diagnostics"], validate=True)
    require(type(observer["pid"]) is int and observer["pid"] > 0 and data
            and observer["holder"] == dict(adapter=data.splitlines()[0].decode(), sole_reader=observer["pid"])
            and 0 <= observer["ready"] - observer["started"] < 15, "Missing CP2102 holder evidence")
    require(0 < len(data) <= 1048576, "Invalid CP2102 recording size")
    lifetime = (WATER_OBSERVER_S if profile == "d04" else contract.D12_OBSERVER_S if profile == "d12" else
                contract.APP_OBSERVER_S if profile in contract.APP_CASES else 1000)
    require(observer["started"] <= observer["ready"] <= item["started"] < observer["closed"]
            <= observer["started"] + lifetime, "Invalid CP2102 observer lifetime")
    if profile == "d04":
        check_water_diagnostics(diagnostics)
    elif profile == contract.C02_SUITE:
        check_c02_diagnostics(diagnostics)
    elif profile in contract.APP_CASES:
        check_app_diagnostics(diagnostics, profile)
    else:
        require(not diagnostics, "Unexpected passive CP2102 diagnostics")
    return observer, data


def verify_recorder(plan, data, runs, *, boot=None):
    """Select the reviewed decoder from the plan, never from a log header."""
    candidate = plan["candidate"]
    build = (candidate["sha256"], candidate["build_stamp"])
    powered = plan["profile"] == contract.C02_SUITE
    from . import exit_evidence
    require((contract.c02_image_ready() if powered else
             plan["profile"] == "c01-passive-v1" and contract.c01_image_ready())
            and build == contract.EXIT_REVIEW_BUILD and plan["source"] == contract.C01_SOURCE
            and plan["recorder"] == contract.C01_RECORDER, "Changed qualification recorder or build")
    return exit_evidence.decode_qualification(data, build, boot, runs, c02=powered)


def recorder_costs(measured, data, drain_s):
    """Keep the raw-capture interface used by the C01/C02 archive readers."""
    return peaks.recorder_costs(measured, len(data), drain_s)


def verify_item(parent, item, index, start):
    plan = parent["plan"]
    expected = claim(parent, f"item-{index}", start, start["boot"])
    if plan["profile"] in contract.APP_CASES:
        from .app_qualification import verify_item as verify_app
        return verify_app(parent, item, expected, start)
    if plan["profile"] == contract.C02_SUITE:
        from .c02 import verify_item as verify_powered
        return verify_powered(parent, item, expected, start)
    report = unseal(item["service"], item["service_sha256"])
    binding = report["binding"]
    checks = service.analyze(report["cases"])
    require(report["status"] == "passed" and report["session"] == parent["session"]
            and report["suite"] == binding["suite"] == service.SUITE and checks == report["host_checks"]
            and binding["image"] == plan["candidate"]["sha256"] and binding["machine_uuid"] == plan["machine"]
            and binding["claim"] == expected and binding["state_sha256"] == parent["state"]
            and binding["approval"] == parent["grant"] and binding["pi_boot"] == parent["pi_boot"]
            and binding["observer"] == item["observer"]["id"], "Unbound passive suite")
    ambient = checks[1]["details"]
    check_ambient(ambient)
    finish = verify_safe(item["witness"], plan, start["history"], entry=False)
    require(finish["boot"] == start["boot"] and finish["recovery_boot"] == start["recovery_boot"]
            and item["drain_s"] >= contract.PERF_DRAIN_S,
            "Incomplete drain or changed boot")
    runs = [start["run"], *(c["details"]["run_id"] for c in checks), finish["run"]]
    observer, data = verify_observer(item)
    c01 = plan["profile"] == "c01-passive-v1"
    measured = (verify_recorder(plan, data, runs, boot=start["boot"]) if c01 else
                perf.verify(data, runs, recorder_version=plan["recorder"]))
    if c01:
        for case, run in zip(report["cases"], runs[1:-1], strict=True):
            check_service(case, run)
        require(len(set(runs)) == 6 and all(type(run) is int for run in runs), "Reused C01 run")
        from . import qualification
        require(all(type(t) in (int, float) and math.isfinite(t) and t >= 0 for t in (
            item["drain_s"], item["started"], observer["started"], observer["ready"], observer["closed"])),
            "Invalid C01 observer clock")
        reader = dict(drain_ms=item["drain_s"] * 1000, elapsed_ms=(observer["closed"] - item["started"]) * 1000)
        screen = qualification.check_capture(measured, runs, start, reader, {}, {}, False)
        require(screen["starts"] == [0, 0], "Unexpected C01 starts")
        review = screen["review"]
    else:
        review = peaks.screen_campaign(measured["sessions"])["review"]
    receipt = dict(claim=expected, boot=start["boot"], runs=runs, witness=finish, checks=checks,
                   reader=data.splitlines()[0].decode(), observer=observer["id"], log=measured["sha256"],
                   service=item["service_sha256"], capture=digest([observer, item["started"], item["drain_s"]]),
                   status="review" if review else "passed", review=review)
    if c01:
        receipt["recorder"] = recorder_costs(measured, data, item["drain_s"])
    return receipt


def verify_installation_option(stage, session, boot):
    target = stage["rom_identity"]
    observed = contract.check_watchdog_option(target.get("watchdog_option"), session, boot, target["devnum"],
                                              stage["artifact_sha256"], target["predecessor_sha256"])
    require(target["serial"] == contract.watchdog_option_policy()["serial"]
            and stage["pi_boot_id"] == boot and stage["role"] == "candidate-1"
            and datetime.fromisoformat(stage["started_at_utc"].replace("Z", "+00:00")) <= observed
            <= datetime.fromisoformat(stage["completed_at_utc"].replace("Z", "+00:00")),
            "Watchdog observation outside the bound installation")


def verify_release_startup(raw, prior):
    """Match v1.3.1 startup to the last verified candidate boot witness on LC-001."""
    contract.pilot_live_stamp(raw, contract.INHIBITED_RELEASE_STAMP)
    boot = contract.safe_boot_count(raw)
    delta = boot - prior["boot"]
    require(delta in (1, 2), "Stale release boot or unexpected boot count")
    # v1.3.1 Watchdog_ShouldRunRecoveryReset records one sticky event before
    # the software reset. Watchdog_InitIwdg records another on the recovery
    # boot observed here. No other change to retained history is qualified.
    recovery = int(delta == 2)
    history = prior["history"]
    if recovery:
        history = dict(sticky=1, sticky_ct=history["sticky_ct"] + 2, raw_sr=3)
    run = raw["run_id"]
    require(type(run) is int and 0 < run < 2**32 and raw.get("aborted") is False
            and not any(raw.get(k) for k in ("reset_report", "reset_capture", "operator_interactions")),
            "Interrupted release SAFE")
    checks = raw["host_checks"]
    require([row["name"] for row in checks] == ["hello_ack", "selftest_start_ack", "goodbye_ack",
                                                "goodbye_done", "selftest_progress_watchdog"]
            and all(row["pass"] is True for row in checks), "Incomplete release handshake")
    for row in checks[:-1]:
        _require_fields(row["details"], dict(run_id=run), "release handshake")
    startup = raw.get("startup_reset_report")
    _require_fields(startup, dict(boot_count=boot, reset_seq32=run, reset_cause=3 if recovery else 2,
                    reset_flags=1 | (history["sticky"] << 2), recovery_boot=recovery,
                    watchdog_sticky_count=history["sticky_ct"], watchdog_raw_sr=history["raw_sr"],
                    fault_count=0, watchdog_count=0, last_fault=0, last_task=0,
                    active_command=0, watchdog_late_task=0), "release startup")
    progress = checks[-1]["details"]
    require(not progress.get("reset_report") and digest(progress.get("startup_reset_report")) == digest(startup),
            "Conflicting release startup reports")
    crash, = (row["metrics"] for row in raw["results"] if row["test_id"] == 1041)
    require(_history(crash) == history, "Changed release watchdog history")
    _require_fields(crash, dict(reset="soft" if recovery else "pin", pending=0, fault="none", task="none",
                                wdg_late="none", wdg_ct=0, fault_ct=0), "release crash record (1041)")
    watchdog, = (row for row in raw["results"] if row["test_id"] == 1042)
    require(watchdog["name"] == "watchdog_supervisor_safe" and watchdog["pass"] is True,
            "Missing release watchdog evidence (1042)")
    _require_fields(watchdog.get("metrics"), dict(arm_result="armed", enabled=1, req_n=4, live_n=4,
                    late_task="none", recovery_boot=recovery, sticky_ct=recovery, raw_sr=3 if recovery else 0,
                    timeout_ms=4000, init_timeout_ms=20), "release watchdog (1042)")


def _check_c01_install(remote, plan):
    """Check the v5 plan and installation on the Pi and again during independent replay."""
    stage = remote["stages"][0]
    candidate = plan["candidate"]
    expected = contract.qualification_plan(candidate, c01=True)
    require(expected["admitted"] and digest(plan) == digest(expected)
            and remote["action"] == "safe-pilot" and not any(k.startswith("attended_") for k in remote)
            and stage["live_build_stamp"] == candidate["build_stamp"]
            and stage["source_commit"] == candidate["commit"]
            and stage["artifact_sha256"] == candidate["sha256"], "Mixed or changed C01 installation")


def verify_c01_close(remote, released_state):
    return verify_single_close(remote, released_state, c02=False)


def verify_single_close(remote, released_state, *, c02, app_scope=None, predecessor=False):
    """Validate the exact release against the candidate's final same-boot witness."""
    service_result = remote["attended_" + app_scope if app_scope else "attended_c02" if c02 else "production_service"]
    parent = service_result["parent"]
    image = contract.app_build(app_scope)[0] if app_scope else contract.C01_IMAGE
    if not (c02 or app_scope or predecessor):
        _check_c01_install(remote, parent["plan"])
    require(service_result["status"] == "passed" and "reset" not in service_result
            and parent["plan"]["profile"] == (app_scope or (contract.C02_SUITE if c02 else "c01-passive-v1"))
            and parent["plan"]["candidate"]["sha256"] == image
            and parent["session"] == remote["transaction_id"], "Unbound qualification session")
    receipt = _verify_single_item(remote, service_result, image, "passed")
    return _verify_release(remote, released_state, receipt, c02=c02, app_scope=app_scope)


def verify_c02_review(remote, released_state):
    """Recheck a reviewed predecessor without granting a new C02 or treating it as a pass."""
    service_result = remote["attended_c02"]
    receipt = _verify_single_item(remote, service_result, contract.C01_IMAGE, "review")
    require(receipt["review"] == list(contract.C03_PRIOR_FLAGS), "Changed C02 timing review")
    _verify_release(remote, released_state, receipt, c02=True)


def _verify_single_item(remote, service_result, image, status):
    parent = service_result["parent"]
    baseline = verify_baseline(service_result["baseline_evidence"], remote["firmware_state_before"]["sha256"])
    item, = service_result["items"]
    start = verify_entry(item, parent["plan"], baseline, None)
    receipt = verify_item(parent, item, 1, start)
    candidate, _ = remote["stages"]
    require(digest(receipt) == item["receipt_sha256"] and receipt["status"] == item["status"] == status
            and candidate["artifact_sha256"] == image
            and start["sha256"] == candidate["collector_evidence"]["sha256"]
            and start["run"] == service_result["prior_run_id"], "Unverified candidate witness")
    return receipt


def _verify_release(remote, released_state, receipt, *, c02, app_scope=None):
    state, raw, final = _release_records(remote[app_scope + "_close" if app_scope else "c02_close" if c02 else "c01_close"], released_state)
    stage = remote["stages"][-1]
    collector = stage["collector_evidence"]
    require(state["flash_transaction_id"] == remote["transaction_id"]
            and remote["firmware_state_after"]["sha256"] == released_state
            and remote["firmware_state_after"]["role"] == state["role"] == "released"
            and stage["live_build_stamp"] == contract.INHIBITED_RELEASE_STAMP
            and stage["rom_identity"]["predecessor_sha256"] == remote["stages"][0]["artifact_sha256"]
            and collector["host_handshake_complete"] is True and not collector["failed_host_checks"]
            and raw["run_id"] == collector["run_id"]
            and digest(raw.get("startup_reset_report")) == digest(collector.get("startup_reset_report"))
            and stage["status"] == "passed" and stage["artifact_sha256"] == contract.INHIBITED_RELEASE
            and stage["role"] == "released-restore"
            and state["safe_evidence_sha256"] == collector["sha256"]
            and stage["safe_validation"]["report_sha256"] == state["safe_evidence_sha256"]
            and state["flash_evidence_sha256"] == stage["log_sha256"]
            and raw["run_id"] == stage["safe_validation"]["run_id"],
            "Unbound qualification release evidence")
    require(raw["run_id"] not in receipt["runs"], "Reused release run")
    verify_release_startup(raw, receipt["witness"])
    return final


def replay(remote, plan, session, operator, released_state):
    """Check the original streams, single-use plan and restored firmware."""
    contract.verify_peak_restoration(remote, contract.INHIBITED_RELEASE, released_state)
    c02 = plan["profile"] == contract.C02_SUITE
    app_scope = plan["profile"] if plan["profile"] in contract.APP_CASES else None
    key = "attended_" + app_scope if app_scope else "attended_c02" if c02 else "production_service"
    pair = remote[key]
    if app_scope:
        require(remote["action"] == "attended-" + app_scope and pair["flash_count"] == 0
                and {"attended_c02", "attended_c03", "attended_c04", "attended_d12", "attended_d03", "production_service",
                     "attended_startup", "attended_sustained"}.intersection(remote) == {key},
                "Mixed standalone app session")
    parent = pair["parent"]
    c01 = plan["profile"] == "c01-passive-v1"
    if c02:
        require(parent["baseline"] == contract.C02_PRIOR["state"] and remote["action"] == "attended-c02"
                and "production_service" not in remote, "Missing C01 restoration or mixed session")
    if c01:
        _check_c01_install(remote, parent["plan"])
    if c01 or c02 or app_scope:
        require(len(pair["items"]) == 1 and "reset" not in pair, "No second item or reset")
    else:
        first, second = pair["items"]
    candidate, release = remote["stages"]
    expected = contract.qualification_plan(plan["candidate"], c01=c01, c02=c02, app_scope=app_scope)
    require(plan["admitted"] is True and digest(plan) == digest(expected)
            and digest(parent["plan"]) == digest(plan)
            and parent["session"] == remote["transaction_id"] == session and parent["operator"] == remote["operator"] == operator
            and parent["workflow"] == remote["preflight"]["workflow_config_canonical_sha256"]
            and parent["state"] == remote["firmware_state_transitions"][1]["sha256"]
            and remote["firmware_state_before"]["sha256"] == parent["baseline"]
            and candidate["artifact_sha256"] == plan["candidate"]["sha256"]
            and candidate["source_commit"] == plan["candidate"]["commit"]
            and candidate["rom_identity"] == parent["target"]
            and candidate["rom_identity"]["predecessor_sha256"] == contract.INHIBITED_RELEASE
            and release["rom_identity"]["predecessor_sha256"] == candidate["artifact_sha256"]
            and candidate["pi_boot_id"] == release["pi_boot_id"] == parent["pi_boot"]
            and remote["attendance"]["status"] == "live"
            and remote["postflight"]["processes"] == [] and remote["status"] == pair["status"] == "passed",
            "Unverified session binding or restoration")
    verify_installation_option(candidate, session, parent["pi_boot"])
    require("watchdog_option" not in release["rom_identity"], "Unexpected release option read")
    for stage in (candidate, release):
        require(stage["rom_identity"]["usb_path"] == plan["usb"]
                and stage["rom_identity"]["policy"] == plan["bench"]
                and stage["rom_identity"]["serial"] == parent["target"]["serial"]
                and stage["safe_validation"]["result_count"] == 30, "Target or SAFE changed")
    baseline = verify_baseline(pair.get("baseline_evidence"), parent["baseline"])
    prior = None
    receipts = []
    for index, item in enumerate(pair["items"], 1):
        start = verify_entry(item, plan, baseline, prior)
        if prior is None:
            require(start["sha256"] == candidate["collector_evidence"]["sha256"]
                    and start["run"] == pair["prior_run_id"], "Wrong installation")
        else:
            reset = pair["reset"]
            require(reset == dict(claim=claim(parent, "reset-only", prior, prior["boot"]),
                                  entry=start, status="passed")
                    and first["observer"]["closed"] <= second["observer"]["started"],
                    "Wrong reset or overlapping captures")
        verified = verify_item(parent, item, index, start)
        if app_scope:
            require(item["review"] == verified["review"] == [], "Unresolved standalone app review")
        require(verified["status"] == item["status"] == "passed" and digest(verified) == item["receipt_sha256"],
                "Changed or incomplete item")
        if prior:
            require(prior["reader"] == verified["reader"] and prior["observer"] != verified["observer"]
                    and not set(prior["runs"]).intersection(verified["runs"]), "Stale reader or reused run")
        receipts.append(verified)
        prior = verified
    if c01 or c02 or app_scope:
        _verify_release(remote, released_state, receipts[0], c02=c02, app_scope=app_scope)
    return receipts
