"""Read-only validation shared by the Pi handoff and Windows replay."""
import base64
from datetime import datetime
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


def verify_baseline(evidence, expected_state):
    """Follow the preflight state digest to the previous release SAFE bytes.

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
    return dict(boot=boot, history=history)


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
    finish = verify_safe(item["witness"], plan, start["history"], entry=False)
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


def verify_installation_option(stage, session, boot):
    target = stage["rom_identity"]
    observed = contract.check_watchdog_option(target.get("watchdog_option"), session, boot, target["devnum"],
                                              stage["artifact_sha256"], target["predecessor_sha256"])
    require(target["serial"] == contract.watchdog_option_policy()["serial"]
            and stage["pi_boot_id"] == boot and stage["role"] == "candidate-1"
            and datetime.fromisoformat(stage["started_at_utc"].replace("Z", "+00:00")) <= observed
            <= datetime.fromisoformat(stage["completed_at_utc"].replace("Z", "+00:00")),
            "Watchdog observation outside the bound installation")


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
    for index, item in enumerate((first, second), 1):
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
        require(verified["status"] == item["status"] == "passed" and digest(verified) == item["receipt_sha256"],
                "Changed or incomplete item")
        if prior:
            require(prior["reader"] == verified["reader"] and prior["observer"] != verified["observer"]
                    and not set(prior["runs"]).intersection(verified["runs"]), "Stale reader or reused run")
        receipts.append(verified)
        prior = verified
    return receipts
