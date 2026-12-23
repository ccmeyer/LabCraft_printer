"""One separately restored Pressure application. No transport or reset selection."""
import base64
import hashlib
import json

from tools import hil_pilot_contract as contract
from .. import app_pressure_report as reference
from ..app_mcu_report import evidence_bytes
from . import attended, inhibited_evidence as proof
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
    """Only the named predecessor decision applies. Never change the journal."""
    trial_for(plan)
    check_predecessor_report(db, session, boot, plan, contract.app_build(plan["profile"]))


def check_predecessor_report(db, session, boot, plan, build):
    """Read-only evidence comparison. This does not grant a trial."""
    prior = plan["prior"]
    if plan["profile"] == "d04":
        row = contract.water_prior_row(db, boot, session)
    else:
        row = db.execute("""SELECT id,binding,boot,state,close_requested,report FROM sessions
                          WHERE id<>? ORDER BY rowid DESC LIMIT 1""", (session,)).fetchone()
    require(row and row[:5] == (prior["session"], prior["grant"], boot, "closed", 0),
            "Missing immediate reviewed app predecessor on this Pi boot")
    report = json.loads(row[5])
    require(digest(report) == prior["report"], "Changed predecessor journal")
    c02 = plan["profile"] == "c03"
    reviewed = {"d12": ("c04", "88500.52"), "d03": ("d12", "125230.871"),
                "d04": ("d03", "124589.64")}.get(plan["profile"])
    key = "attended_" + (reviewed[0] if reviewed else "c02" if c02 else "c03")
    result = report[key]
    parent = result["parent"]
    item, = result["items"]
    image, stamp = build
    require(report["transaction_id"] == parent["session"] == prior["session"]
            and report["action"] == key.replace("_", "-") and parent["grant"] == prior["grant"]
            and parent["pi_boot"] == boot and report["attendance"]["status"] == "live"
            and report["status"] == result["status"] == "failed"
            and item["status"] == ("review" if reviewed or c02 else "failed")
            and report["postflight"]["processes"] == [] and "reset" not in result
            and parent["plan"]["candidate"] == dict(commit=prior["commit"], sha256=image, build_stamp=stamp),
            "Changed predecessor build, verdict or closing evidence")
    contract.verify_peak_restoration(report, contract.INHIBITED_RELEASE, prior["state"])
    proof.verify_installation_option(report["stages"][0], prior["session"], boot)
    if reviewed:
        profile, peak = reviewed
        baseline = contract.app_prior(profile)
        require(digest(result) == prior["service"] and parent["plan"]["profile"] == profile
                and parent["plan"]["prior"] == baseline
                and parent["baseline"] == baseline["state"] == report["firmware_state_before"]["sha256"]
                and result["error"] == "Pressure timing review required"
                and item.get("receipt_sha256") == prior["receipt"] and "rejected_samples" not in item
                and item["review"] == [f"host_status_gap peak {peak} us exceeds 85000 us"],
                f"{plan['profile'].upper()} requires the exact owner-reviewed v5 {profile.upper()} timing exception")
        proof.verify_baseline(report[profile + "_close"], prior["state"])
    elif c02:
        require(digest(result) == prior["service"] and parent["plan"]["profile"] == contract.C02_SUITE
                and parent["plan"]["prior"] == contract.C02_PRIOR
                and parent["baseline"] == contract.C02_PRIOR["state"] == report["firmware_state_before"]["sha256"]
                and result["error"] == "Pressure timing review required"
                and item.get("receipt_sha256") == prior["receipt"] and "rejected_samples" not in item
                and item["review"] == list(contract.C03_PRIOR_FLAGS),
                "C03 requires the exact owner-reviewed v5 C02 timing exception")
        proof.verify_c02_review(report, prior["state"])
    else:
        # No C03 pass receipt exists. Only this archived report, app and
        # release can use the decision documented in docs/hil_9m_c04.md.
        require(digest(result) == prior["service"] and parent["plan"]["profile"] == "c03"
                and parent["plan"]["prior"] == contract.C03_PRIOR
                and parent["baseline"] == contract.C03_PRIOR["state"] == report["firmware_state_before"]["sha256"]
                and result["error"] == "App and recorder shutdown clocks disagree"
                and "receipt_sha256" not in item and "rejected_samples" not in item
                and item["app_sha256"] == prior["app"], "C04 requires the exact reviewed v5 C03 failure")
        saved = proof.unseal(item["app"], prior["app"])
        require(saved["status"] == "passed" and saved["session"] == prior["session"]
                and digest(saved["host_checks"]) == digest(attended.monitored(
                    contract.APP_CASES["c03"]).confirm(saved["events"])), "Changed C03 app checks")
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
            and binding["commit"] == plan["candidate"]["commit"] and binding["image"] == plan["candidate"]["sha256"]
            and binding["checkout"] == contract.PRINT_CHECKOUT and binding["release"] == contract.INHIBITED_RELEASE
            and binding["machine_uuid"] == contract.LC001_MACHINE_UUID and binding["safe_run"],
            "Unbound Pressure qualification child")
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
    from . import exit_evidence
    from .candidate import assess_app_capture
    case = "D01+D02" if plan["profile"] == "d12" else plan["profile"].upper()
    session = events[0]["session"] if case in exit_evidence.EXIT else None
    measured = exit_evidence.decode_app(data, build, start["boot"], runs, case, session)
    measured["capture_bytes"] = len(data)
    require(sum(row["elapsed_ms"] for row in measured["sessions"]) + item["drain_s"] * 1000
            <= (observer["closed"] - item["started"]) * 1000, "App capture exceeds reader lifetime")
    result = assess_app_capture(case, events, measured, item["drain_s"], trial.case, trial.plan, checks)
    return dict(claim=expected, boot=start["boot"], runs=runs, witness=finish, checks=checks,
                reader=data.splitlines()[0].decode(), observer=observer["id"], log=measured["sha256"],
                app=item["app_sha256"], capture=digest([observer, item["started"], item["drain_s"]]),
                assessment=result, status=result["status"], review=result["review"])
