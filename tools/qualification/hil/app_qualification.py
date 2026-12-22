"""One separately restored Pressure v4 application. No transport or reset selection."""
import base64
import hashlib
import json

from tools import hil_pilot_contract as contract, pressure_performance_log as recorder
from .. import app_pressure_report as reference
from ..app_mcu_report import evidence_bytes
from . import attended, inhibited_evidence as proof, replay
from .batch import digest, require


def trial_for(plan):
    scope = plan["profile"]
    require(scope in contract.APP_CASES and plan["admitted"] is True
            and digest(plan) == digest(contract.app_plan(plan["candidate"], scope)),
            "Unapproved app qualification")
    trial = attended.monitored(contract.APP_CASES[scope])
    require(digest(trial.identity()) == digest(plan["items"][0]["hil"]), "Changed app recipe or check")
    return trial


def verify_predecessor(db, session, boot, plan):
    """Only the named C02 and C04 exceptions apply. Never change the journal."""
    trial_for(plan)
    prior = plan["prior"]
    row = db.execute("""SELECT id,binding,boot,state,close_requested,report FROM sessions
                      WHERE id<>? ORDER BY rowid DESC LIMIT 1""", (session,)).fetchone()
    require(row and row[:5] == (prior["session"], prior["grant"], boot, "closed", 0),
            "Missing immediate reviewed app predecessor on this Pi boot")
    report = json.loads(row[5])
    require(digest(report) == prior["report"], "Changed predecessor journal")
    c02 = plan["profile"] == "c03"
    c04 = plan["profile"] == "d12"
    key = "attended_c04" if c04 else "attended_c02" if c02 else "attended_c03"
    result = report[key]
    parent = result["parent"]
    item, = result["items"]
    expected = "failed" if c02 or c04 else "passed"
    require(report["transaction_id"] == parent["session"] == prior["session"]
            and report["action"] == key.replace("_", "-") and parent["grant"] == prior["grant"]
            and parent["pi_boot"] == boot and report["attendance"]["status"] == "live"
            and report["status"] == result["status"] == expected
            and item["status"] == ("review" if c04 else expected)
            and report["postflight"]["processes"] == [] and "reset" not in result
            and parent["plan"]["candidate"] == dict(commit=prior["commit"], sha256=contract.C01_IMAGE,
                                                    build_stamp=contract.C01_STAMP),
            "Changed predecessor build, verdict or closing evidence")
    contract.verify_peak_restoration(report, contract.INHIBITED_RELEASE, prior["state"])
    proof.verify_installation_option(report["stages"][0], prior["session"], boot)
    if c04:
        require(parent["plan"]["profile"] == "c04" and parent["plan"]["prior"] == contract.C03_REVIEW
                and item["receipt_sha256"] == prior["receipt"] and "rejected_samples" not in item
                and item["review"] == ["pulseP peak 115001 us exceeds 110000 us"],
                "D12 requires the exact owner-reviewed C04 timing exception")
        proof.verify_baseline(report["c04_close"], prior["state"])
    elif c02:
        require("receipt_sha256" not in item and "rejected_samples" in item
                and parent["plan"]["profile"] == contract.C02_SUITE,
                "C02 owner decision does not match the original failure")
        # The immutable report digest includes the original rejected stream and
        # release SAFE. Its independently reviewed replay is bound in the plan.
        proof.verify_baseline(report["c02_close"], prior["state"])
    else:
        require(item["receipt_sha256"] and not item["review"] and "rejected_samples" not in item
                and parent["plan"]["profile"] == "c03" and parent["plan"]["prior"] == contract.C02_REVIEW,
                "C04 requires the reviewed C03 pass")
        proof.verify_baseline(report["c03_close"], prior["state"])


def bind(binding, parent, entry, context):
    plan = parent["plan"]
    trial = trial_for(plan)
    require(parent["baseline"] == plan["prior"]["state"] and digest(context) == parent["app_context_sha256"],
            "Wrong released predecessor or development context")
    binding.update(suite=reference.SUITE, plan=plan, hil=trial.identity(), action=trial.case.action,
                   safe_run=entry["run"], commit=plan["candidate"]["commit"], release=plan["release"][1],
                   operator=parent["operator"], checkout=contract.PRINT_CHECKOUT,
                   state_path=context["state_path"], data_root=context["data_root"],
                   store_id=context["store_id"], machine_id=context["machine_id"])


def check_binding(binding, session):
    plan = binding["plan"]
    trial = trial_for(plan)
    trial.require_binding(binding)
    require(binding["claim"]["step"] == "item-1" and binding["claim"]["session"] == session
            and binding["commit"] == plan["candidate"]["commit"] and binding["image"] == contract.C01_IMAGE
            and binding["checkout"] == contract.PRINT_CHECKOUT and binding["release"] == contract.INHIBITED_RELEASE
            and binding["machine_uuid"] == contract.LC001_MACHINE_UUID and binding["safe_run"],
            "Unbound Pressure v4 child")
    return trial


def capture(target, item, binding):
    raw = (target / (binding["action"] + ".json")).read_bytes()
    app = json.loads(raw)
    require(evidence_bytes(app) == raw and digest(app["binding"]) == digest(binding)
            and app["status"] == "passed", "Unverified application report")
    item.update(app=base64.b64encode(raw).decode(), app_sha256=hashlib.sha256(raw).hexdigest())


def verify_item(parent, item, expected, start):
    plan = parent["plan"]
    app = proof.unseal(item["app"], item["app_sha256"])
    bound = app["binding"]
    trial = check_binding(bound, parent["session"])
    require(evidence_bytes(app) == base64.b64decode(item["app"], validate=True)
            and app["status"] == "passed" and app["suite"] == reference.SUITE
            and app["session"] == parent["session"] and bound["safe_run"] == start["run"]
            and digest(bound["plan"]) == digest(plan) and digest(bound["claim"]) == digest(expected)
            and bound["approval"] == parent["grant"] and bound["operator"] == parent["operator"]
            and bound["pi_boot"] == parent["pi_boot"] and bound["state_sha256"] == parent["state"]
            and bound["observer"] == item["observer"]["id"] and parent["baseline"] == plan["prior"]["state"]
            and not {"pressure", "service", "rejected_samples"}.intersection(item),
            "Unbound app or mixed qualification evidence")
    context = {k: bound[k] for k in ("state_path", "data_root", "store_id", "machine_id")}
    require(digest(context) == parent["app_context_sha256"], "Changed app development context")
    events = app["events"]
    checks = trial.confirm(events)
    require(digest(checks) == digest(app["host_checks"]), "Changed app host checks")
    finish = proof.verify_safe(item["witness"], plan, start["history"], entry=False)
    require(finish["boot"] == start["boot"] and finish["recovery_boot"] == start["recovery_boot"]
            and item["drain_s"] >= contract.PERF_DRAIN_S, "Changed app boot or incomplete drain")
    runs = [start["run"], events[0]["seq"], finish["run"]]
    observer, data = proof.verify_observer(item, profile=plan["profile"])
    candidate = plan["candidate"]
    build = (candidate["sha256"], candidate["build_stamp"])
    if plan["profile"] == "d12":
        measured = recorder.verify(data, runs, app_pairs=0, recorder_version=plan["recorder"], recorder_build=build)
        measured["capture_bytes"] = len(data)
    else:
        measured = recorder.verify_app(data, runs, trial.case.action, recorder_version=plan["recorder"],
                                       recorder_build=build)
    require(sum(row["elapsed_ms"] for row in measured["sessions"]) + item["drain_s"] * 1000
            <= (observer["closed"] - observer["ready"]) * 1000, "App capture exceeds reader lifetime")
    result = replay.assess(trial.case, trial.plan, events, checks, measured, synthetic=False, drain_s=item["drain_s"])
    require(result["status"] != "failed", result.get("error", "App assertion failed"))
    return dict(claim=expected, boot=start["boot"], runs=runs, witness=finish, checks=checks,
                reader=data.splitlines()[0].decode(), observer=observer["id"], log=measured["sha256"],
                app=item["app_sha256"], capture=digest([observer, item["started"], item["drain_s"]]),
                assessment=result, status=result["status"], review=result["review"])
