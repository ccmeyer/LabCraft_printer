"""Standalone application qualifications with simulated SSH, DFU, UART and GPIO."""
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
    from tests.fakes.pressure_candidate import _diagnostics
    return _diagnostics("D01+D02" if scope == "d12" else scope.upper())


def exercise_dry(folder, permit, rig):
    vacuum = permit.binding["plan"]["profile"] == "d03"
    fault = rig.fault
    from test_app_mcu_suite import Controller, Model, suite
    from tools.qualification import app_pressure
    from tests.fakes.dry_regulators import ClockTrace, DryBoard

    class AlternatingClock(ClockTrace):
        def record(self, kind, **fields):
            super().record(kind, **fields)
            if kind == "status" and self.events[-1]["case"] == ("vacuum" if vacuum else "working-R"):
                # 67 ms between messages, 134 ms for either status chunk.
                self.now += 47_000_000
                if fault == "stale-hold" and len(self.events) > 150:
                    self.now += 50_000_000
                row = self.events[-1]
                row["at_ns"] = self.now
                if vacuum and 220 < len(self.events) < 224:
                    if fault == "vacuum-floor" and "Pressure_R" in row:
                        row["Pressure_R"] = 240
                    if fault == "print-limit" and "Pressure_P" in row:
                        row["Pressure_P"] = 6007
                    if fault == "vacuum-drift" and "Pressure_R" in row:
                        row["Pressure_R"] += 121
                    if fault == "inactive" and "P" in row:
                        row["refuel_active"] = 0
                    if fault == "lost-width" and "Refuel_width" in row:
                        row["Refuel_width"] = 2000
                    if fault == "stale-seq":
                        row["Last_retired"] = 6
            if kind == "status" and fault == "width-pending" and self.events[-1]["case"] == "restore":
                # Let Qt call the continuation while the independent trace lacks retirement.
                self.events[-1]["Last_retired"] = 7

    class Board(DryBoard):
        def pairs(self, count):
            if vacuum:
                if self.seq in (2, 3, 5, 10):
                    return b""
                if self.seq == 7:
                    count += 453
                return super().pairs(count)
            if self.seq in (5, 27):
                # Paired enable/disable commands are acknowledged in one burst.
                return b""
            if fault == "peer-home" and self.seq == 2:
                self.pos[1] += 1
            if fault == "active-home" and self.seq == 4:
                self.active[0] = 1
            if fault == "wrong-way" and self.seq == 7:
                self.pos[0] = 240
            if fault == "missed" and self.executing:
                self.executing = False
            if fault == "moving" and self.paused:
                first = super().pairs(count - 1)
                self.pos[1] += 1
                return first + super().pairs(1)
            if fault == "contact-paused" and self.paused:
                permit.db.execute("UPDATE inhibited_contact_v1 SET contact=NULL")
            if self.seq == 8 and fault == "hold-drift":
                first = super().pairs(count)
                self.feedback = [2512, 2200]
                return first + super().pairs(2)
            if self.seq == 8:
                count += 113  # More than 15 s of paired status after settling.
            return super().pairs(count)

    board = Board()
    trace = AlternatingClock()
    model = Model(profile=suite.UART_PROFILE, config_root=folder / "config",
                  experiments_root=folder / "experiments", calibration_memory_root=folder / "memory")
    cls = app_pressure.VacuumMachine if vacuum else app_pressure.DryMachine
    machine = cls(model, trace, permit.write, serial_factory=lambda *a, **kw: board, black_box_log_dir=folder)
    board.trace = trace
    rig.events = trace.events
    machine._control_clock = lambda: trace.now + (90_000_000 if fault == (
        "stale-resume" if board.paused else "stale-pause") else 0)
    controller = Controller(machine, model, profile=suite.UART_PROFILE)
    run = app_pressure.run_vacuum if vacuum else app_pressure.run_dry
    run(machine, controller, trace, permit)
    assert not board.is_open
    trace.events[-1]["at_ns"] += 550_000_000  # Model vent completion.
    return trace.events


@pytest.fixture
def app(rig, pilot, qapp, monkeypatch):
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
        if bound["plan"]["profile"] in ("d12", "d03"):
            try:
                events = exercise_dry(folder, permit, rig)
            except (ValueError, TimeoutError) as exc:
                rig.worker_error = str(exc)
                return 2
        else:
            events = rig.events = exercise(folder, trial.case.action, permit=permit)
            from tests.fakes.pressure_candidate import model_startup_reset, model_sustained
            model = model_startup_reset if bound["plan"]["profile"] == "c03" else model_sustained
            model(events)
            events[-1]["at_ns"] += 550_000_000
        rig.ids.append(events[0]["seq"])
        record = dict(status="passed", binding=deepcopy(bound), suite=bound["suite"], session=session,
                      events=events, host_checks=trial.confirm(events))
        if rig.fault == "changed-recipe":
            record["binding"]["hil"]["plan_sha256"] = "0"*64
        (folder / (bound["action"] + ".json")).write_bytes(app_mcu_report.evidence_bytes(record))
        return 0

    def child(command, **kw):
        rig.workers.append(kw["cwd"].name)
        assert kw["timeout"] == (450 if "d12" in pilot.last_request else 340)
        assert kw["env"]["QT_QPA_PLATFORM"] == "offscreen"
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


@pytest.mark.parametrize("rig", ["c03", "c04", "d12", "d03"], indirect=True)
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
    assert receipt["assessment"]["observed"]["perf"]["starts"] == ((200, 200) if scope == "c04" else (0, 0))
    assert len(receipt["checks"]) == {"c03": 11, "c04": 6, "d12": 26, "d03": 6}[scope]
    assert [g["visits"] for g in receipt["assessment"]["recorder"]["generations"]] == [12, 12, 12]
    if scope == "d12":
        assert app.plan["recorder"] == 5 and app.plan["pairs"] == 0
        assert app.plan["items"][0]["hil"]["check_revision"] == 2
        assert "4.5 psi setpoints with transient margin" in app.plan["fixture"]
        assert app.plan["items"][0]["hil"]["revision"] == 3
        assert [e["command"] for e in app.events if e["kind"] == "tx" and e["case"].startswith("high-")] == [
            ["ABSOLUTE_PRESSURE_P", 5570, 0, 0], ["ABSOLUTE_PRESSURE_R", 5570, 0, 0]]
        assert receipt["assessment"]["mcu_per_host"] == 1.0 and "exit" not in receipt["assessment"]
    if scope == "d03":
        record = receipt["assessment"]["exit"]
        assert (record["sequence"], record["prior"], record["restored"]) == (9, 764, 2075)
        assert record["session"] == app.events[0]["session"]
        assert receipt["assessment"]["dwell"]["hold_ms"] >= 60000
        assert app.plan["pairs"] == 0 and app.plan["items"][0]["controls"] == []
        assert [e["seq"] for e in app.events if e["kind"] == "tx"] == list(range(1, 12))
    if scope == "c03":
        assert app.plan["recorder"] == 5
        result = receipt["assessment"]["exit"]
        assert result["session"] == app.events[0]["session"]
        assert (result["sequence"], result["prior"], result["restored"]) == (13, 1638, 2075)
    if scope == "c04":
        assert app.plan["recorder"] == 5 and app.plan["pairs"] == 200
        assert "exit" not in receipt["assessment"]
        assert receipt["assessment"]["mcu_per_host"] == 1.0
        windows = receipt["assessment"]["peak_windows"]
        assert {k: len(v["ending_pulses"]) for k, v in windows.items()} == {
            "adjacent": 1, "print": 2, "refuel": 2,
        }
    check_timed_wrapper(app, pilot, tmp_path, monkeypatch, None, code, remote)


@pytest.mark.parametrize("rig", ["c04"], indirect=True)
@pytest.mark.parametrize("fault", ["v4-log", "exit-boot", "exit-active", "missing-timer", "wrong-starts",
                                    "wrong-window", "missing-arm"])
def test_c04_requires_complete_sustained_recording(app, pilot, fault):
    app.fault = fault
    code, remote = app.execute()
    item, = remote["attended_c04"]["items"]
    assert code and item["status"] == "failed" and "receipt_sha256" not in item
    assert app.workers == ["item-1"] and pilot.dispatched == [pilot.corrected, pilot.release]
    assert remote["final_evidence_verified"] and remote["bench_exit"]["result"]["restored"]


@pytest.mark.parametrize("rig", ["c03", "d03"], indirect=True)
@pytest.mark.parametrize("fault", [
    "v4-log", "exit-boot", "exit-active", "exit-session", "exit-sequence", "exit-ambient",
    "exit-retirement", "exit-travel", "exit-waits",
])
def test_vacuum_requires_complete_bound_exit(app, pilot, fault):
    app.fault = fault
    code, remote = app.execute()
    assert code != 0 and remote["status"] == "failed"
    item, = remote["attended_" + app.plan["profile"]]["items"]
    assert item["status"] == "failed" and not item.get("receipt_sha256")
    assert app.workers == ["item-1"] and not app.pulses
    assert pilot.dispatched == [pilot.corrected, pilot.release]
    assert remote["final_evidence_verified"] and remote["bench_exit"]["result"]["restored"]


@pytest.mark.parametrize("rig", ["c03", "c04", "d12", "d03"], indirect=True)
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


@pytest.mark.parametrize("rig", ["c03", "c04", "d12", "d03"], indirect=True)
def test_exclusive_grant_and_replay(app, pilot):
    code, remote = app.execute()
    assert code == 0
    request = pilot.last_request
    scope = app.plan["profile"]
    other = "c03" if scope == "c04" else "c04"
    via_pi = pilot.worker["session_grant"]
    assert via_pi(request) == contract.candidate_grant(request, 1)
    if scope == "d03":
        assert "at -1 psi for 60 seconds" in request["attended_confirmation"]
        stale = deepcopy(request)
        stale["d03"]["plan"]["items"][0]["hold_s"] = 15
        with pytest.raises(ValueError):
            via_pi(stale)
        with pytest.raises(ValueError):
            via_pi(dict(request, attended_confirmation=contract.APP_CONFIRMATIONS["d12"]))
    if scope == "d12":
        grant = request["attended_confirmation"]
        assert "setpoints up to 4.5 psi" in grant
        with pytest.raises(ValueError):
            via_pi(dict(request, attended_confirmation=grant.replace("4.5 psi", "5 psi")))
        stale = deepcopy(request)
        stale["d12"]["plan"]["items"][0]["hil"].update(
            revision=2, plan_sha256="a05b26bafe27921138f0bc71be86c8e81682f59ba668620d56cf52f95da8fdfe")
        with pytest.raises(ValueError):
            via_pi(stale)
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


@pytest.mark.parametrize("rig", ["d12"], indirect=True)
@pytest.mark.parametrize("problem,last,paused,error", [
    ("peer-home", 2, False, "Peer moved"),
    ("active-home", 4, False, "Regulation active"),
    ("wrong-way", 7, False, "wrong-way"),
    ("hold-drift", 8, False, "Lost regulation"),
    ("stale-hold", 8, False, "Stale working hold"),
    ("missed", 21, False, "before confirmed"),
    ("stale-pause", 21, False, "late dry control"),
    ("moving", 21, True, "not stationary"),
    ("stale-resume", 21, True, "late dry control"),
    ("contact-paused", 21, True, "Lost contact"),
])
def test_d12_stops_before_next_write(app, pilot, problem, last, paused, error):
    app.fault = problem
    code, remote = app.execute()
    assert code != 0 and error in app.worker_error
    assert [e["seq"] for e in app.events if e["kind"] == "tx"] == list(range(1, last + 1))
    assert [e["kind"] for e in app.events if e["kind"] in ("tx_PAUSE", "tx_RESUME")] == (
        ["tx_PAUSE"] if paused else [])
    assert app.workers == ["item-1"] and not app.pulses
    assert pilot.dispatched == [pilot.corrected, pilot.release] and remote["final_evidence_verified"]
    assert remote["status"] == "failed" and len(remote["attended_d12"]["items"]) == 1


@pytest.mark.parametrize("rig", ["d03"], indirect=True)
@pytest.mark.parametrize("problem, last, error", [
    ("stale-hold", 7, "Stale working hold"),
    ("vacuum-floor", 7, "outside fixture bounds"),
    ("print-limit", 7, "outside fixture bounds"),
    ("vacuum-drift", 7, "Pressure outside hold band"),
    ("inactive", 7, "Regulation interrupted"),
    ("lost-width", 7, "Lost saved refuel width"),
    ("stale-seq", 7, "Stale dwell sequence"),
    ("width-pending", 8, "Exit preceded width completion"),
])
def test_d03_stops_before_restore_or_exit(app, pilot, problem, last, error):
    app.fault = problem
    code, remote = app.execute()
    assert code != 0 and error in app.worker_error
    assert [e["seq"] for e in app.events if e["kind"] == "tx"] == list(range(1, last + 1))
    assert app.workers == ["item-1"] and not app.pulses
    assert pilot.dispatched == [pilot.corrected, pilot.release] and remote["final_evidence_verified"]
    assert remote["status"] == "failed" and len(remote["attended_d03"]["items"]) == 1


@pytest.mark.parametrize("rig", ["d12"], indirect=True)
@pytest.mark.parametrize("fault", ["exit-boot", "exit-active", "missing-arm", "v4-log"])
def test_d12_requires_v5_homing_with_no_exit(app, pilot, fault):
    app.fault = fault
    code, remote = app.execute()
    item, = remote["attended_d12"]["items"]
    assert code and item["status"] == "failed" and "receipt_sha256" not in item
    assert remote["final_evidence_verified"] and pilot.dispatched == [pilot.corrected, pilot.release]


@pytest.mark.parametrize("rig", ["d12"], indirect=True)
def test_d12_replays_controls_hold_and_d01_boundary(app, pilot):
    from dataclasses import replace
    from tools.qualification.hil import dry_session
    code, remote = app.execute()
    assert code == 0
    trial = dry_session.trial()
    rows = {row["name"]: row["details"] for row in trial.confirm(app.events)}
    assert rows["working-R"]["hold_ms"] >= 15000
    assert rows["working-R"]["max_stream_gap_ns"] == {"pressure": 134_000_000, "position": 134_000_000}
    assert rows["working-R"]["hold_span_counts"] == [0, 0]
    stale = deepcopy(app.events)
    hold = [e for e in stale if e["kind"] == "status" and e["case"] == "working-R"]
    hold[70]["at_ns"] += 37_000_000
    with pytest.raises(ValueError, match="Stale working hold status"):
        trial.confirm(stale)
    assert rows["rise-R"]["pause_ms"] > 0
    assert rows["rise-R"]["settled_us"] > rows["rise-R"]["lag_five_counts_us"] > 0
    assert rows["high-P"]["overshoot_counts"] == 0
    assert rows["reverse-R"]["net_steps"][1] < 0
    assert rows["trim-P"]["travel_steps"] == [0, 0]
    assert rows["reset-P"]["net_steps"] == [250, 0]
    assert rows["rehome"]["endpoint"] == [250, 250]
    assert rows["reset-P"]["endpoint"] == [500, 250]
    assert rows["reset-R"]["endpoint"] == [500, 500]
    stages = list(trial.plan.stages)
    stages[6] = replace(stages[6], hold_s=1)
    changed = replace(trial, plan=replace(trial.plan, stages=tuple(stages)))
    assert changed.identity() != trial.identity()
    for fault in ("missing", "duplicate", "wrong-seq", "reboot", "drop", "short", "interrupt", "peer", "fault"):
        events = deepcopy(app.events)
        idx = next(i for i, e in enumerate(events) if e["kind"] == "tx_PAUSE")
        sample = next(e for e in events if e.get("Transport_paused") and "cmd_depth" in e)
        if fault == "missing":
            events.pop(idx)
        elif fault == "duplicate":
            events.insert(idx, events[idx])
        elif fault == "wrong-seq":
            events[idx]["seq"] = 21
        elif fault == "reboot":
            sample["Regulator_motion"]["session"] += 1
        elif fault == "drop":
            events.remove(sample)
        elif fault == "short":
            for e in events:
                e["at_ns"] //= 2
        elif fault == "interrupt":
            sample["Last_retired"] = 21
        elif fault == "peer":
            next(e for e in events if e["case"] == "reset-R" and "P" in e)["P"] -= 1
        else:
            sample["drop_total"] = 1
        with pytest.raises(ValueError):
            trial.confirm(events)


@pytest.mark.parametrize("rig, target, peak", [("c04", "d12", "88500.52"), ("d12", "d03", "125230.871")], indirect=["rig"])
def test_dry_requires_exact_reviewed_predecessor(app, pilot, monkeypatch, target, peak):
    app.fault = "review"
    code, remote = app.execute()
    previous = app.plan["profile"]
    key = "attended_" + previous
    assert code != 0 and remote["final_evidence_verified"]
    parent = remote[key]["parent"]
    boot = parent["pi_boot"]
    with closing(sqlite3.connect(":memory:")) as db:
        with closing(sqlite3.connect(app.root / "sessions.sqlite")) as source:
            source.backup(db)
        row = db.execute("SELECT report FROM sessions WHERE id=?", (app.key,)).fetchone()
        report = json.loads(row[0])
        item, = report[key]["items"]
        prior = dict(commit=pilot.commit, image=local.C01_IMAGE, session=app.key, grant=parent["grant"],
                     state=firmware.file_sha256(pilot.state), receipt=item["receipt_sha256"], replay="8"*64)
        monkeypatch.setattr(local, previous.upper() + "_PARENT", None)
        monkeypatch.setattr(local, target.upper() + "_PARENT", "d"*40)
        candidate = dict(commit="e"*40, sha256=local.C01_IMAGE, build_stamp=local.C01_STAMP)

        def authorize(record):
            db.execute("UPDATE sessions SET report=? WHERE id=?", (json.dumps(record), app.key))
            monkeypatch.setattr(local, target.upper() + "_PRIOR", dict(prior, report=digest(record),
                                                        service=digest(record[key])))
            return local.app_plan(candidate, target)

        with pytest.raises(ValueError, match="v5 " + previous.upper() + " timing"):
            verify_predecessor(db, "next", boot, authorize(report))
        item["review"] = [f"host_status_gap peak {peak} us exceeds 85000 us"]
        plan = authorize(report)
        verify_predecessor(db, "next", boot, plan)
        with pytest.raises(ValueError):
            verify_predecessor(db, "next", "different", plan)
        for mutation in (dict(status="passed"), dict(review=[]), dict(review=["another excursion"]),
                         dict(receipt_sha256="0"*64), dict(rejected_samples={})):
            bad = deepcopy(report)
            bad[key]["items"][0].update(mutation)
            with pytest.raises(ValueError):
                verify_predecessor(db, "next", boot, authorize(bad))


@pytest.mark.parametrize("scope", ["d12", "d03"])
def test_dry_timed_runner_imports_with_only_script_directory(tmp_path, scope):
    from pathlib import Path
    import sys

    # Isolate the script from pytest's extra repository and app search paths.
    script_dir = Path(__file__).resolve().parents[1] / "tools"
    probe = """import sys, json
sys.path.insert(0, sys.argv[1])
import run_timed_safe_pilot as runner
print(json.dumps(runner._app_identity(sys.argv[2])))
"""
    result = subprocess.run([sys.executable, "-I", "-B", "-c", probe, str(script_dir), scope],
                            cwd=tmp_path, capture_output=True, check=True, text=True, timeout=30)
    assert json.loads(result.stdout)["plan_sha256"] == contract.APP_PLAN_SHA256[scope]


def test_d12_requires_the_v5_review_and_the_exact_image(monkeypatch):
    for key in ("C01", "C02", "C03", "C04", "D03", "INHIBITED"):
        monkeypatch.setattr(contract, key + "_PARENT", None)
    monkeypatch.setattr(contract, "D12_PARENT", "b"*40)
    image = dict(commit="d"*40, sha256=contract.C01_IMAGE, build_stamp=contract.C01_STAMP)
    plan = contract.app_plan(image, "d12")
    assert plan["admitted"] and plan["reviewed_image"] and plan["recorder"] == 5
    assert plan["prior"] == contract.D12_PRIOR
    assert plan["attempts"] == plan["observers"] == 1 and plan["resets"] == plan["pairs"] == 0
    for wrong in (dict(sha256=contract.V4_IMAGE, build_stamp=contract.V4_STAMP), dict(build_stamp="other")):
        old = contract.app_plan(dict(image, **wrong), "d12")
        assert not old["admitted"] and not old["reviewed_image"]
    for bad in (None, contract.C04_REVIEW, dict(contract.D12_PRIOR, service=""), dict(contract.D12_PRIOR, receipt="")):
        monkeypatch.setattr(contract, "D12_PRIOR", bad)
        assert not contract.app_plan(image, "d12")["admitted"]


def test_v4_cannot_qualify_any_v5_app(monkeypatch):
    image = dict(commit="d"*40, sha256=contract.V4_IMAGE, build_stamp=contract.V4_STAMP)
    for key in ("C01_PARENT", "C02_PARENT", "C03_PARENT", "C04_PARENT", "D12_PARENT", "D03_PARENT", "INHIBITED_PARENT"):
        monkeypatch.setattr(contract, key, None)
    monkeypatch.setattr(contract, "C04_PRIOR", None)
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
    assert not contract.app_plan(image, "c03")["admitted"]
    for wrong in (dict(sha256=contract.SHUTDOWN_PREVIEW_IMAGE), dict(build_stamp="other")):
        assert not contract.app_plan(dict(image, **wrong), "c03")["admitted"]


@pytest.mark.parametrize("scope", ["c03", "c04", "d12", "d03"])
def test_only_expected_app_diagnostics(scope):
    data = diagnostics(scope)
    evidence.check_app_diagnostics(data, scope)
    for bad in (C02_DIAGNOSTICS, data[:-1], data + b"LC-DIAG fault\n", data.replace(b"0x20013650", b"0x20014778"),
                data.replace(b"initial_raw=released", b"initial_raw=pressed"), diagnostics("c04" if scope == "c03" else "c03")):
        with pytest.raises(ValueError):
            evidence.check_app_diagnostics(bad, scope)


@pytest.mark.parametrize("rig", ["c03"], indirect=True)
def test_c04_requires_reviewed_closed_c03(app, pilot, monkeypatch):
    from tools.qualification.hil import candidate as replay_v5

    def historical_clock_failure(*args):
        raise ValueError("App and recorder shutdown clocks disagree")

    monkeypatch.setattr(replay_v5, "_app_clock", historical_clock_failure)
    code, remote = app.execute()
    assert code and remote["final_evidence_verified"]
    parent = remote["attended_c03"]["parent"]
    boot = parent["pi_boot"]
    with closing(sqlite3.connect(":memory:")) as db:
        with closing(sqlite3.connect(app.root / "sessions.sqlite")) as source:
            source.backup(db)
        report = json.loads(db.execute("SELECT report FROM sessions WHERE id=?", (app.key,)).fetchone()[0])
        result = report["attended_c03"]
        item, = result["items"]
        prior = dict(commit=pilot.commit, image=local.C01_IMAGE, session=app.key, grant=parent["grant"],
                     state=firmware.file_sha256(pilot.state), report=digest(report), replay="8"*64,
                     service=digest(result), app=item["app_sha256"])
        monkeypatch.setattr(local, "C03_PARENT", None)
        monkeypatch.setattr(local, "C04_PARENT", "d"*40)
        monkeypatch.setattr(local, "C04_PRIOR", prior)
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
        for mutation in (dict(status="passed"), dict(receipt_sha256="0"*64), dict(rejected_samples={}), dict(app_sha256="0"*64)):
            bad = deepcopy(report)
            bad["attended_c03"]["items"][0].update(mutation)
            db.execute("UPDATE sessions SET report=? WHERE id=?", (json.dumps(bad), app.key))
            # Even a matching digest cannot approve an incomplete predecessor.
            monkeypatch.setattr(local, "C04_PRIOR", dict(prior, report=digest(bad),
                                                         service=digest(bad["attended_c03"])))
            with pytest.raises(ValueError):
                verify_predecessor(db, "next", boot, local.app_plan(candidate, "c04"))


@pytest.mark.parametrize("rig", ["c03", "c04", "d12", "d03"], indirect=True)
def test_apps_cannot_borrow_a_legacy_or_other_pin(app, pilot, monkeypatch):
    scope = next(s for s in local.APP_CASES if local.app_parent(s))
    image, stamp = local.app_build(scope)
    candidate = dict(commit=pilot.commit, sha256=image, build_stamp=stamp)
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
    others = [s.upper() + "_PARENT" for s in local.APP_CASES if s != scope]
    for key in ("INHIBITED_PARENT", "C01_PARENT", "C02_PARENT", *others):
        with monkeypatch.context() as patch:
            patch.setattr(local, key, "a"*40)
            assert not local.app_plan(candidate, scope)["admitted"]
            assert not local.c02_preview(candidate)["admitted"]
            assert not local.inhibited_plan(candidate, c01=True)["admitted"]
