"""Read-only validation shared by the Pi handoff and Windows replay."""
import base64
import hashlib
import json
from uuid import UUID, uuid5

from tools import firmware_safe_hil, hil_pilot_contract as contract, pressure_performance_log as perf
from .. import production_service as service
from . import batch, peaks
from .batch import digest, require


def unseal(encoded, expected):
    raw = base64.b64decode(encoded, validate=True)
    require(hashlib.sha256(raw).hexdigest() == expected, "Evidence digest changed")
    return json.loads(raw)


def verify_safe(data, plan, cause, *, entry):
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
    # Generic SAFE also accepts an explicitly skipped watchdog. That cannot
    # witness a healthy handoff between two service suites.
    watchdog, = (r for r in raw["results"] if r["test_id"] == 1042)
    wd = watchdog["metrics"]
    require(watchdog["name"] == "watchdog_supervisor_safe" and watchdog["pass"] is True
            and wd["arm_result"] == "armed" and wd["late_task"] == "none"
            and all(type(wd[k]) is int for k in ("enabled", "live_n", "req_n", "recovery_boot"))
            and wd["enabled"] == 1 and wd["live_n"] == wd["req_n"] > 0
            and wd["recovery_boot"] in (0, 1) and (cause != "pin" or wd["recovery_boot"] == 0),
            "Watchdog unavailable or recovery boot at reset boundary")
    if entry:
        require(startup and all(type(startup[k]) is int for k in (
                    "boot_count", "reset_seq32", "reset_cause", "recovery_boot", "fault_count",
                    "watchdog_count", "last_fault", "active_command", "watchdog_late_task"))
                and startup["recovery_boot"] == wd["recovery_boot"]
                and startup["boot_count"] == boot and startup["reset_seq32"] == run
                and startup["reset_cause"] == {"soft": 3, "pin": 2}[cause]
                and all(startup[k] == 0 for k in ("fault_count", "watchdog_count", "last_fault",
                                                  "active_command", "watchdog_late_task")),
                "Uncorrelated or faulted startup reset report")
    else:
        require(not startup, "Unexpected restart during passive service")
    crash, = (r["metrics"] for r in raw["results"] if r["test_id"] == 1041)
    require(crash["reset"] == cause and crash["pending"] == 0 and crash["fault"] == "none"
            and crash["wdg_late"] == "none" and crash["wdg_ct"] == crash["fault_ct"] == 0,
            "Unexpected reset, crash or watchdog evidence")
    return dict(boot=boot, run=run, cause=cause, recovery_boot=wd["recovery_boot"], sha256=data["sha256"])


def claim(parent, step, prior, boot):
    return dict(session=parent["session"], request=str(uuid5(UUID(parent["session"]), step)),
                step=step, boot=boot, predecessor=digest(prior), approval=digest(parent))


def verify_item(parent, item, index, start):
    plan = parent["plan"]
    expected = claim(parent, f"item-{index}", start, start["boot"])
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
    require(all(abs(ambient["raw" + i] - 1638) <= 44 for i in "01"), "Pressure outside ambient tolerance")
    finish = verify_safe(item["witness"], plan, start["cause"], entry=False)
    require(finish["boot"] == start["boot"] and finish["recovery_boot"] == start["recovery_boot"]
            and item["drain_s"] >= contract.PERF_DRAIN_S,
            "Incomplete drain or changed boot")
    runs = [start["run"], *(c["details"]["run_id"] for c in checks), finish["run"]]
    observer = item["observer"]
    data = base64.b64decode(observer["log"], validate=True)
    errors = base64.b64decode(observer["diagnostics"], validate=True)
    require(type(observer["pid"]) is int and observer["pid"] > 0 and data
            and observer["holder"] == dict(adapter=data.splitlines()[0].decode(), sole_reader=observer["pid"])
            and 0 <= observer["ready"] - observer["started"] < 15, "Missing CP2102 holder evidence")
    require(0 < len(data) <= 1048576 and not errors.strip() and
            observer["started"] <= observer["ready"] <= item["started"] < observer["closed"]
            <= observer["started"] + 1000, "Observer error or invalid lifetime")
    measured = perf.verify(data, runs, recorder_version=plan["recorder"])
    review = peaks.screen_campaign(measured["sessions"])["review"]
    return dict(claim=expected, boot=start["boot"], runs=runs, witness=finish, checks=checks,
                reader=data.splitlines()[0].decode(), observer=observer["id"], log=measured["sha256"],
                service=item["service_sha256"], capture=digest([observer, item["started"], item["drain_s"]]),
                status="review" if review else "passed", review=review)


def replay(remote, plan, session, operator, released_state):
    """Require both original raw streams. A child pass cannot stand in for recovery."""
    contract.verify_peak_restoration(remote, contract.INHIBITED_RELEASE, released_state)
    pair = remote["production_service"]
    parent = pair["parent"]
    first, second = pair["items"]
    candidate, release = remote["stages"]
    require(plan["admitted"] is True and digest(plan) == digest(contract.inhibited_plan(plan["candidate"]))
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
    for stage in (candidate, release):
        require(stage["rom_identity"]["usb_path"] == plan["usb"]
                and stage["rom_identity"]["serial"] == parent["target"]["serial"]
                and stage["safe_validation"]["result_count"] == 30, "Target or SAFE changed")
    prior = None
    receipts = []
    for index, item in enumerate((first, second), 1):
        start = verify_safe(item["entry"], plan, "soft" if index == 1 else plan["reset"]["expected"], entry=True)
        if prior is None:
            require(start["sha256"] == candidate["collector_evidence"]["sha256"]
                    and start["run"] == pair["prior_run_id"], "Wrong installation")
        else:
            reset = pair["reset"]
            require(reset == dict(claim=claim(parent, "reset-only", prior, prior["boot"]),
                                  entry=start, status="passed") and start["boot"] == prior["boot"] + 1
                    and first["observer"]["closed"] <= second["observer"]["started"],
                    "Wrong reset or overlapping captures")
        verified = verify_item(parent, item, index, start)
        require(verified["status"] == item["status"] == "passed" and digest(verified) == item["receipt_sha256"],
                "Changed or incomplete item")
        if prior:
            require(prior["reader"] == verified["reader"] and prior["observer"] != verified["observer"]
                    and not set(prior["runs"]).intersection(verified["runs"]), "Stale reader or reused run")
        receipts.append(verified)
        prior = verified
    return receipts
