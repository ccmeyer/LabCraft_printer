"""Standalone v4 application qualifications with simulated SSH, DFU, UART and GPIO."""
from contextlib import closing
from copy import deepcopy
import json
import sqlite3
import subprocess

import pytest

from test_app_pressure import exercise
from test_inhibited_pair import bench, check_timed_wrapper, contract, evidence, firmware, pilot, rig
from tests.fakes.diagnostic_qualification import C02_DIAGNOSTICS
from tools import hil_pilot_contract as local
from tools.qualification import app_mcu_report, app_mcu_session
from tools.qualification.hil.app_qualification import verify_predecessor
from tools.qualification.hil.batch import digest
from tools.qualification.hil import app_qualification, inhibited


def diagnostics(scope):
    p, r, start_r, start_p = C02_DIAGNOSTICS.splitlines(keepends=True)
    lines = [p, r, start_p, start_r]
    if scope == "c03":
        lines.extend([start_p, start_r, r, start_r,
                      b"LC-DIAG [PReg] Vacuum mode active target=764 prep=20000\n",
                      start_r, b"LC-DIAG [PReg] Vacuum mode exited restore=2075\n"])
    return b"".join(lines)


@pytest.fixture
def app(rig, qapp, monkeypatch):
    def prior(db, session, boot, plan):
        app_qualification.trial_for(plan)
        assert session == rig.key and plan["prior"]["state"] == rig.baseline
        if rig.fault == "missing-prior":
            raise ValueError("Missing reviewed predecessor")
        rig.diagnostics = diagnostics(plan["profile"])
        if rig.fault == "extra-diag":
            rig.diagnostics += b"LC-DIAG unreviewed\n"

    def collect(permit, session, folder):
        bound = permit.binding
        trial = app_qualification.check_binding(bound, session)
        if rig.fault == "lost-contact":
            with permit.db:
                permit.db.execute("UPDATE inhibited_contact_v1 SET contact=NULL")
            with pytest.raises(ValueError, match="Lost contact"):
                permit.write(lambda: pytest.fail("write after contact loss"))
            return 2
        events = rig.events = exercise(folder, trial.case.action, permit=permit)
        rig.ids.append(events[0]["seq"])
        record = dict(status="passed", binding=deepcopy(bound), suite=bound["suite"], session=session,
                      events=events, host_checks=trial.confirm(events))
        if rig.fault == "changed-recipe":
            record["binding"]["hil"]["plan_sha256"] = "0"*64
        (folder / (bound["action"] + ".json")).write_bytes(app_mcu_report.evidence_bytes(record))
        return 0

    def child(command, **kw):
        rig.workers.append(kw["cwd"].name)
        assert kw["timeout"] == 340 and kw["env"]["QT_QPA_PLATFORM"] == "offscreen"
        token = kw["env"]["LABCRAFT_QUALIFICATION_APP_PERMIT"]
        with monkeypatch.context() as patch:
            patch.chdir(kw["cwd"])
            code = inhibited.app_child(rig.key, token)
            with pytest.raises(ValueError, match="spent"):
                inhibited.app_child(rig.key, token)
        return subprocess.CompletedProcess(command, code, "", "")

    rig.app_child = child
    monkeypatch.setattr(app_qualification, "verify_predecessor", prior)
    monkeypatch.setattr(app_mcu_session, "collect", collect)
    return rig


@pytest.mark.parametrize("rig", ["c03", "c04"], indirect=True)
def test_single_app_and_timed_replay(app, pilot, tmp_path, monkeypatch):
    code, remote = app.execute()
    scope = app.plan["profile"]
    result = remote.get("attended_" + scope, {})
    assert code == 0, (remote.get("failure"), result.get("error"), app.wrapper.get("failure"))
    assert app.workers == app.logs == ["item-1"]
    assert app.starts == ["candidate-1", "inhibited-item-1-witness"] and len(app.option_commands) == 3
    assert "reset" not in result and not app.pulses and pilot.dispatched == [pilot.corrected, pilot.release]
    final = firmware.file_sha256(pilot.state)
    receipt, = evidence.replay(remote, app.plan, app.key, remote["operator"], final)
    assert receipt["assessment"]["observed"]["perf"]["starts"] == ((0, 0) if scope == "c03" else (200, 200))
    assert len(receipt["checks"]) == (11 if scope == "c03" else 6)
    assert [g["visits"] for g in receipt["assessment"]["recorder"]["generations"]] == [12, 12, 12]
    check_timed_wrapper(app, pilot, tmp_path, monkeypatch, None, code, remote)


@pytest.mark.parametrize("rig", ["c03", "c04"], indirect=True)
@pytest.mark.parametrize("fault", [
    "missing-prior", "no-reader", "lost-contact", "changed-recipe", "reset-in-witness", "proof-replaced",
    "extra-diag", "review", "truncate", "v3-log", "reader-too-short", "release-failure",
])
def test_interruption_never_repeats_or_advances(app, pilot, fault):
    app.fault = fault
    code, remote = app.execute()
    case = remote["attended_" + app.plan["profile"]]
    assert code != 0 and remote["status"] == "failed" and len(case["items"]) == 1
    assert not app.pulses and "reset" not in case
    if fault in ("missing-prior", "no-reader"):
        assert not pilot.dispatched and not app.option_commands and not app.workers
        assert remote["unchanged_release_sha256"] == app.baseline
    else:
        assert app.workers == ["item-1"] and pilot.dispatched == [pilot.corrected, pilot.release]
        if fault == "release-failure":
            assert not remote["final_evidence_verified"]
        else:
            assert remote["final_evidence_verified"] and remote["bench_exit"]["result"]["restored"]
        if fault == "review":
            assert case["items"][0]["review"] and case["items"][0]["status"] == "review"
        if fault in ("lost-contact", "changed-recipe"):
            assert app.starts == ["candidate-1"]


@pytest.mark.parametrize("rig", ["c03", "c04"], indirect=True)
def test_exclusive_grant_and_replay(app, pilot):
    code, remote = app.execute()
    assert code == 0
    request = pilot.last_request
    scope = app.plan["profile"]
    other = "c03" if scope == "c04" else "c04"
    via_pi = pilot.worker["session_grant"]
    assert via_pi(request) == contract.candidate_grant(request, 1)
    for mutation in ({"action": contract.APP_CASES[scope]}, {"attended_confirmation": contract.APP_CONFIRMATIONS[other]},
                     {"operator": "  "}, {other: request[scope]}, {"c02": request[scope]}, {"pressure_trains": 1},
                     {"attended_2104_id": app.key}, {"production_service_id": app.key},
                     {scope: dict(request[scope], released_state="0"*64)}, {"bench_mode": False}):
        with pytest.raises(ValueError):
            via_pi(dict(request, **mutation))
    for change in (dict(items=app.plan["items"] * 2), dict(reset=dict(count=1)), dict(prior={}),
                   dict(attempts=2), dict(observers=True), dict(profile=other), dict(reserve_s=0)):
        with pytest.raises(ValueError):
            via_pi(dict(request, **{scope: dict(request[scope], plan=dict(app.plan, **change))}))
    final = firmware.file_sha256(pilot.state)
    for fault in ("observer", "item", "extra", "witness", "recovery", "reset", "grant", "case"):
        bad = deepcopy(remote)
        work = bad["attended_" + scope]
        item, = work["items"]
        if fault == "observer":
            item["observer"]["diagnostics"] = ""
        elif fault == "extra":
            bad["production_service"] = {}
        elif fault == "reset":
            work["reset"] = {}
        elif fault == "item":
            item["app_sha256"] = "0"*64
        elif fault == "witness":
            item["witness"] = item["entry"]
        elif fault == "grant":
            work["parent"]["grant"] = "0"*64
        elif fault == "case":
            bad["action"] = "attended-" + other
        else:
            bad[scope + "_close"]["safe"] = ""
        with pytest.raises(ValueError):
            evidence.replay(bad, app.plan, app.key, remote["operator"], final)


def test_v4_requires_its_own_pin_and_review(monkeypatch):
    image = dict(commit="d"*40, sha256=contract.C01_IMAGE, build_stamp=contract.C01_STAMP)
    for key in ("C01_PARENT", "C02_PARENT", "C03_PARENT", "C04_PARENT", "INHIBITED_PARENT"):
        monkeypatch.setattr(contract, key, None)
    monkeypatch.setattr(contract, "C03_REVIEW", None)
    for scope in contract.APP_CASES:
        plan = contract.app_plan(image, scope)
        assert not plan["admitted"] and plan["reset"]["count"] == 0
        assert len(plan["items"]) == plan["max_attempts"] == plan["observers"] == 1
        assert plan["install_s"] + plan["items"][0]["seconds"] + plan["reserve_s"] < plan["maximum_s"]
        with pytest.raises(ValueError):
            contract.app_pressure_preview(contract.APP_CASES[scope], image["sha256"])
    monkeypatch.setattr(contract, "C04_PARENT", "a"*40)
    assert not contract.app_ready("c04")
    monkeypatch.setattr(contract, "C03_PARENT", "b"*40)
    assert not contract.app_ready("c03")
    monkeypatch.setattr(contract, "C04_PARENT", None)
    assert contract.app_ready("c03")
    for wrong in (dict(sha256=contract.SHUTDOWN_PREVIEW_IMAGE), dict(build_stamp="other")):
        assert not contract.app_plan(dict(image, **wrong), "c03")["admitted"]


@pytest.mark.parametrize("scope", ["c03", "c04"])
def test_only_expected_app_diagnostics(scope):
    data = diagnostics(scope)
    evidence.check_app_diagnostics(data, scope)
    for bad in (C02_DIAGNOSTICS, data[:-1], data + b"LC-DIAG fault\n", data.replace(b"0x20013650", b"0x20014778"),
                data.replace(b"initial_raw=released", b"initial_raw=pressed"), diagnostics("c04" if scope == "c03" else "c03")):
        with pytest.raises(ValueError):
            evidence.check_app_diagnostics(bad, scope)


@pytest.mark.parametrize("rig", ["c03"], indirect=True)
def test_c04_requires_reviewed_closed_c03(app, pilot, monkeypatch):
    code, remote = app.execute()
    assert code == 0
    parent = remote["attended_c03"]["parent"]
    boot = parent["pi_boot"]
    with closing(sqlite3.connect(":memory:")) as db:
        with closing(sqlite3.connect(app.root / "sessions.sqlite")) as source:
            source.backup(db)
        report = json.loads(db.execute("SELECT report FROM sessions WHERE id=?", (app.key,)).fetchone()[0])
        prior = dict(commit=pilot.commit, image=local.C01_IMAGE, session=app.key, grant=parent["grant"],
                     state=firmware.file_sha256(pilot.state), report=digest(report), replay="8"*64)
        monkeypatch.setattr(local, "C03_PARENT", None)
        monkeypatch.setattr(local, "C04_PARENT", "d"*40)
        monkeypatch.setattr(local, "C03_REVIEW", prior)
        candidate = dict(app.plan["candidate"], commit="e"*40)
        plan = local.app_plan(candidate, "c04")
        verify_predecessor(db, "next", boot, plan)
        for field, value in (("state", "recovery-required"), ("close_requested", 1), ("binding", "stale"),
                             ("boot", "new"), ("id", "previous"), ("report", "{}")):
            db.execute("SAVEPOINT trial")
            db.execute(f"UPDATE sessions SET {field}=? WHERE id=?", (value, app.key))
            with pytest.raises(ValueError):
                verify_predecessor(db, "next", boot, plan)
            db.execute("ROLLBACK TO trial")
        for mutation in (dict(status="failed"), dict(review=["unresolved"]), dict(rejected_samples={})):
            bad = deepcopy(report)
            bad["attended_c03"]["items"][0].update(mutation)
            db.execute("UPDATE sessions SET report=? WHERE id=?", (json.dumps(bad), app.key))
            # Even a matching digest cannot approve an incomplete predecessor.
            monkeypatch.setattr(local, "C03_REVIEW", dict(prior, report=digest(bad)))
            with pytest.raises(ValueError):
                verify_predecessor(db, "next", boot, local.app_plan(candidate, "c04"))


@pytest.mark.parametrize("rig", ["c03", "c04"], indirect=True)
def test_apps_cannot_borrow_a_legacy_or_other_pin(app, pilot, monkeypatch):
    scope = next(s for s in local.APP_CASES if local.app_parent(s))
    candidate = dict(commit=pilot.commit, sha256=local.C01_IMAGE, build_stamp=local.C01_STAMP)
    plan = local.app_plan(candidate, scope)
    assert plan["admitted"]
    assert local.pilot_images([pilot.commit], lambda _: pilot.corrected, pilot.release,
                              single_candidate=True, app_scope=scope) == [candidate]
    with pytest.raises(ValueError):
        local.pilot_images([pilot.commit], lambda _: pilot.corrected, pilot.release, single_candidate=True)
    for change in (dict(c01=True), dict(c02=True), dict(pressure_trains=1), dict(inhibited_pair=True),
                   dict(production_service=True), dict(pressure_freshness=True)):
        with pytest.raises(ValueError):
            local.pilot_images([pilot.commit], lambda _: pilot.corrected, pilot.release,
                               single_candidate=True, app_scope=scope, **change)
    for key in ("INHIBITED_PARENT", "C01_PARENT", "C02_PARENT", "C04_PARENT" if scope == "c03" else "C03_PARENT"):
        with monkeypatch.context() as patch:
            patch.setattr(local, key, "a"*40)
            assert not local.app_plan(candidate, scope)["admitted"]
            assert not local.c02_preview(candidate)["admitted"]
            assert not local.inhibited_plan(candidate, c01=True)["admitted"]
