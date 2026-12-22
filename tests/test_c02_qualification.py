"""Run the real C02 supervisors, owner and collector against fake LC-001 devices."""
import base64
from contextlib import closing
from copy import deepcopy
import hashlib
import io
import json
from pathlib import Path
import sqlite3
import subprocess

import pytest

from test_inhibited_pair import bench, contract, evidence, firmware, local, pilot, rig
from tests.fakes.diagnostic_qualification import C02_DIAGNOSTICS, _pressure
from tests.fakes.pressure_shutdown import pulse_stamp
from tools import attended_pressure, pressure_performance_log
from tools.qualification.hil import app_qualification, c02
from tools.qualification.hil.batch import digest


def test_only_reviewed_v5_can_use_c02_parent(monkeypatch):
    for key in ("C01", "INHIBITED", "C03", "C04", "D12"):
        monkeypatch.setattr(contract, key + "_PARENT", None)
    monkeypatch.setattr(contract, "C02_PARENT", "2"*40)
    image = dict(sha256=contract.C01_IMAGE, build_stamp=contract.C01_STAMP)
    assert contract.c02_preview(image)["admitted"]
    assert contract.pressure_profile("attended-c02", image["sha256"])["recorder_version"] == 5
    for scope in contract.APP_CASES:
        preview = contract.app_plan(image, scope)
        assert preview["reviewed_image"] is (scope in ("c03", "c04"))
        assert not preview["admitted"]
    for changed in (dict(image, sha256=contract.V4_IMAGE), dict(image, build_stamp=contract.V4_STAMP)):
        assert not contract.c02_preview(changed)["reviewed_image"]
    for key, changed in (("C02_PRIOR_BUILD", contract.SHUTDOWN_REVIEW_BUILD),
                         ("C01_SOURCE", contract.V4_SOURCE), ("C01_RECORDER", 4)):
        with monkeypatch.context() as patch:
            patch.setattr(contract, key, changed)
            assert not contract.c02_preview(image)["admitted"]
            assert not contract.pressure_profile("attended-c02", image["sha256"])["cp2102_capture"]


@pytest.fixture
def powered(rig, monkeypatch):
    rig.wire = []

    def predecessor(db, session, boot):
        assert session == rig.key
        if rig.fault == "missing-prior":
            raise ValueError("missing prior C01")

    def uart(args, *, attended_pressure):
        scope = attended_pressure
        probe = args.profile == "SAFE"
        run = scope.new_run_id()
        rig.ids.append(run)
        raw = _pressure(run, rig.boot, probe)
        for pulse in raw["results"][4:]:
            metrics = pulse["metrics"]
            metrics["start_us"] = pulse_stamp(metrics["start_us"])
        raw["results"][0]["metrics"]["build_epoch"] = contract.C01_STAMP
        raw["results"][1]["metrics"]["sticky_ct"] = 10

        def write(frame):
            rig.wire.append(frame)
            if rig.fault == "uncertain-write" and frame == b"FULL":
                return 0
            return len(frame)

        if not probe and rig.fault == "lost-contact":
            with scope.db:
                scope.db.execute("UPDATE inhibited_contact_v1 SET contact=NULL")
        if probe:
            with pytest.raises(ValueError, match="probe"):
                scope.start(write, b"early", run, "FULL")
        if rig.fault == "uncertain-write" and not probe:
            with pytest.raises(OSError):
                scope.start(write, b"FULL", run, "FULL")
            with pytest.raises(ValueError):
                scope.start(write, b"retry", scope.new_run_id(), "FULL")
            return 1
        scope.start(write, args.profile.encode(), run, args.profile)
        with pytest.raises(ValueError):
            scope.start(write, b"duplicate", scope.new_run_id(), args.profile)
        if probe:
            if rig.fault == "bad-probe":
                raw["results"][2]["metrics"]["actuated"] = 1
        else:
            if rig.fault == "restart":
                raw["results"][1]["metrics"]["boot"] += 1
            if rig.fault == "wrong-image":
                raw["results"][0]["metrics"]["build_epoch"] = "other"
            if rig.fault == "watchdog":
                raw["results"][1]["metrics"]["sticky_ct"] += 1
            if rig.fault == "revoked":
                with scope.db:
                    scope.db.execute("UPDATE sessions SET close_requested=1 WHERE id=?", (rig.key,))
            scope.progress(write, run, scope.ready_stage, raw["results"][:2])
            if rig.fault == "trace":
                raw["trace_frames_hex"] = []
        Path(args.out).write_text(json.dumps(raw))
        return 0

    def child(command, **kw):
        rig.workers.append(kw["cwd"].name)
        with monkeypatch.context() as patch:
            patch.chdir(kw["cwd"])
            patch.setenv(c02.Session.permit_env, kw["env"][c02.Session.permit_env])
            code = c02.collect(rig.key)
            patch.setenv(c02.Session.permit_env, kw["env"][c02.Session.permit_env])
            with pytest.raises(ValueError, match="spent"):
                c02.collect(rig.key)
        return subprocess.CompletedProcess(command, code, "", "")

    rig.powered_child = child
    monkeypatch.setattr(c02, "verify_predecessor", predecessor)
    monkeypatch.setattr(attended_pressure.uart, "run", uart)
    monkeypatch.setattr(attended_pressure, "time", type("Time", (), dict(sleep=lambda _: None)))
    return rig


def test_c02_diagnostics_match_recorded_startup_and_allow_async_homes():
    # The digest comes from HIL-8E.7's original debug-reader.stderr.
    assert hashlib.sha256(C02_DIAGNOSTICS).hexdigest() == (
        "4abc9b51bbfb863c4d85991a72d4b573f3ed5fd35bd4a5eaa6a3f10b71120d95")
    # Exercise the Pi's routing function with CR-terminated controller lines.
    scope = {}
    exec(pressure_performance_log.ROUTING, scope)
    performance, diagnostics = io.BytesIO(), io.BytesIO()
    for line in C02_DIAGNOSTICS.splitlines():
        scope["route"](line.removeprefix(b"LC-DIAG ") + b"\r", performance, diagnostics)
    assert performance.getvalue() == b"" and diagnostics.getvalue() == C02_DIAGNOSTICS
    evidence.check_c02_diagnostics(diagnostics.getvalue())
    home_p, home_r, refuel, print_start = C02_DIAGNOSTICS.splitlines(keepends=True)
    evidence.check_c02_diagnostics(home_r + home_p + refuel.replace(b"14778", b"14760")
                                   + print_start.replace(b"13650", b"13638"))
    for damaged in (home_p + home_p + refuel + print_start, home_p + home_r + print_start + refuel,
                    home_p + refuel + home_r + print_start, home_p + home_r + refuel + refuel):
        with pytest.raises(ValueError, match="C02"):
            evidence.check_c02_diagnostics(damaged)


@pytest.mark.parametrize("old,new", [
    (b"Home 3", b"Home 2"), (b"pin=2048", b"pin=4096"), (b"activeHigh=1", b"activeHigh=0"),
    (b"initial_raw=released", b"initial_raw=PRESSED"), (b"initial_stable=released", b"initial_stable=PRESSED"),
    (b"stable_cycles=0", b"stable_cycles=5"), (b"timebase=1", b"timebase=0"),
    (b"port=1", b"port=0"), (b"START", b"STOP"), (b"START", b"START fault"),
    (b"0x20014778", b"0x20013650"), (b"0x20014778", b"(nil)"), (b"0x20014778", b"0x00000000"),
    (b"0x20014778", b"0x20020000"), (b"0x20014778", b"0x20014779"),
    (b"0x20014778", b"0x20014778 fault"), (b"0x20014778", b"0x20014778\x00"),
    (b"LC-DIAG ", b""), (b"LC-DIAG ", b"\xff"), (b"\n", b"\r\n"),
])
def test_c02_rejects_malformed_or_contradictory_line(old, new):
    assert old in C02_DIAGNOSTICS
    with pytest.raises(ValueError, match="C02"):
        evidence.check_c02_diagnostics(C02_DIAGNOSTICS.replace(old, new, 1))


@pytest.mark.parametrize("rig", ["c02"], indirect=True)
@pytest.mark.parametrize("stream", [
    b"", C02_DIAGNOSTICS[:-1], C02_DIAGNOSTICS + b"\n", C02_DIAGNOSTICS * 2,
    C02_DIAGNOSTICS + b"LC-DIAG [Regulator] fault port=0 phase=10 reason=9\n",
    C02_DIAGNOSTICS + b"LC-DIAG [Pressure] source=control check=flat\n",
    C02_DIAGNOSTICS + b"LC-DIAG [Home] failure latched\n",
    b"RuntimeError: reader disconnected\n" + C02_DIAGNOSTICS,
], ids=["empty", "truncated", "blank-line", "repeated", "regulator", "pressure", "home", "reader"])
def test_invalid_diagnostics_fail_the_item_and_still_restore(powered, pilot, stream):
    powered.diagnostics = stream
    code, remote = powered.execute()
    result = remote["attended_c02"]
    item, = result["items"]
    assert code != 0 and remote["status"] == result["status"] == item["status"] == "failed"
    assert "C02 diagnostics" in result["error"] and "receipt_sha256" not in item
    assert base64.b64decode(item["observer"]["diagnostics"]) == stream
    assert len(powered.wire) == 3 and powered.workers == ["item-1"]
    assert pilot.dispatched == [pilot.corrected, pilot.release]
    assert remote["final_evidence_verified"] and remote["bench_exit"]["result"]["restored"]


@pytest.mark.parametrize("rig", ["c01", "pair"], indirect=True)
def test_passive_sessions_reject_even_valid_c02_startup(rig, pilot):
    rig.diagnostics = C02_DIAGNOSTICS
    code, remote = rig.execute()
    assert code != 0 and remote["status"] == "failed"
    assert "passive CP2102 diagnostics" in remote["production_service"]["error"]
    assert not rig.pulses and pilot.dispatched == [pilot.corrected, pilot.release]
    assert remote["final_evidence_verified"] and remote["bench_exit"]["result"]["restored"]


@pytest.mark.parametrize("rig", ["c02"], indirect=True)
def test_windows_replay_binds_even_valid_diagnostic_bytes(powered, pilot):
    code, remote = powered.execute()
    assert code == 0
    item, = remote["attended_c02"]["items"]
    assert base64.b64decode(item["observer"]["diagnostics"]) == C02_DIAGNOSTICS
    for stream in (C02_DIAGNOSTICS.replace(b"14778", b"14760"), C02_DIAGNOSTICS + b"LC-DIAG [Home 4] canceled\n"):
        item["observer"]["diagnostics"] = base64.b64encode(stream).decode()
        with pytest.raises(ValueError, match="Changed or incomplete item|C02 diagnostics"):
            evidence.replay(remote, powered.plan, powered.key, remote["operator"], firmware.file_sha256(pilot.state))


@pytest.mark.parametrize("rig", ["c02"], indirect=True)
def test_c02_checks_every_pulse_against_recorder_clock(powered, pilot):
    from tools.qualification.hil import peaks

    code, remote = powered.execute()
    assert code == 0
    parent = remote["attended_c02"]["parent"]
    item, = remote["attended_c02"]["items"]
    work = evidence.unseal(item["pressure"], item["pressure_sha256"])
    last = work["train"]["run_id"]
    pulses = [row["metrics"] for row in work["train"]["results"][4:]]
    trace = dict(run_id=last, generation=3, pulses=pulses)
    runs = [work["binding"]["entry"]["run"], work["probe"]["run_id"], last]
    capture = evidence.verify_recorder(parent["plan"], base64.b64decode(item["observer"]["log"]), runs,
                                       boot=work["binding"]["entry"]["boot"])
    train = capture["sessions"][-1]
    peaks.compare_trace(train, trace)
    # Leave the five peak records unchanged. The final pulse now lies
    # beyond the first idle snapshot, even with 2 ms clock tolerance.
    train["export"]["idle"]["ms"] = 510
    with pytest.raises(ValueError, match="pre-shutdown"):
        peaks.compare_trace(train, trace)


@pytest.mark.parametrize("rig", ["c02"], indirect=True)
def test_c02_one_probe_one_train_release(powered, pilot):
    code, remote = powered.execute()
    assert code == 0, (remote.get("failure"), remote.get("attended_c02", {}).get("error"), powered.wrapper.get("failure"))
    assert powered.workers == powered.logs == ["item-1"]
    assert len(powered.option_commands) == 3 and powered.starts == ["candidate-1"]
    assert not powered.pulses and pilot.dispatched == [pilot.corrected, pilot.release]
    assert powered.wire[:2] == [b"SAFE", b"FULL"] and len(powered.wire) == 3
    assert "production_service" not in remote and "reset" not in remote["attended_c02"]
    final = firmware.file_sha256(pilot.state)
    receipt, = evidence.replay(remote, powered.plan, powered.key, remote["operator"], final)
    assert receipt["starts"] == [10, 10] and receipt["details"]["completed_timers"] == 20
    assert receipt["generations"] == 3 and receipt["details"]["span_us"] > 0
    assert receipt["recorder"]["version"] == powered.plan["recorder"] == 5
    assert [row["visits"] for row in receipt["recorder"]["generations"]] == [12, 12, 12]
    assert [row["run"] for row in receipt["recorder"]["generations"]] == receipt["runs"]
    assert "vent_spike" not in receipt["details"]


@pytest.mark.parametrize("rig", ["c02"], indirect=True)
def test_c02_records_filtered_vent_spike_and_replays_after_restoration(powered, pilot):
    powered.fault = "vent-spike"
    code, remote = powered.execute()
    assert code == 0 and remote["status"] == "passed"
    assert powered.wire[:2] == [b"SAFE", b"FULL"] and len(powered.wire) == 3
    assert pilot.dispatched == [pilot.corrected, pilot.release]
    assert remote["final_evidence_verified"] and remote["bench_exit"]["result"]["restored"]
    final = firmware.file_sha256(pilot.state)
    receipt, = evidence.replay(remote, powered.plan, powered.key, remote["operator"], final)
    note = receipt["details"]["vent_spike"]
    assert not receipt["review"] and note["run_id"] == receipt["runs"][-1]
    assert note["rise_raw"] == 265 and note["from_open_us"] == 15000
    assert note["rejection"]["reason"] == "spike" and note["recovered_raw"] == 1900
    assert note["through_export_gap_us"] == 10000
    assert note["gap_us"] == receipt["details"]["sample_gaps_us"][-1][0] == 19992
    assert receipt["recorder"]["generations"][-1]["max_us"]["freshP"] == 19992
    item, = remote["attended_c02"]["items"]
    del receipt["details"]["vent_spike"]
    item["receipt_sha256"] = digest(receipt)
    with pytest.raises(ValueError):
        evidence.replay(remote, powered.plan, powered.key, remote["operator"], final)


@pytest.mark.parametrize("rig", ["c02"], indirect=True)
@pytest.mark.parametrize("fault,writes", [
    ("missing-prior", 0), ("no-reader", 0), ("lost-contact", 1), ("bad-probe", 1),
    ("wrong-image", 2), ("uncertain-write", 2), ("restart", 2), ("watchdog", 2), ("revoked", 2),
    ("trace", 3), ("truncate", 3), ("review", 3), ("release-failure", 3),
    ("reject", 3), ("reject-mismatch", 3), ("reject-overlap", 3), ("vent-review", 3),
    ("wrong-window", 3), ("v3-log", 3), ("v4-log", 3), ("reader-too-short", 3),
    ("exit-boot", 3), ("exit-active", 3), ("arm", 3), ("missing-arm", 3),
])
def test_c02_fail_closed_restores_without_retry(powered, pilot, fault, writes):
    powered.fault = fault
    code, remote = powered.execute()
    assert code != 0 and remote["status"] == "failed", remote["attended_c02"]["status"]
    assert len(powered.wire) == writes and not powered.pulses
    if fault in ("missing-prior", "no-reader"):
        assert not pilot.dispatched and not powered.option_commands
        assert remote["unchanged_release_sha256"] == powered.baseline
    else:
        assert pilot.dispatched == [pilot.corrected, pilot.release]
        if fault == "release-failure":
            assert not remote["final_evidence_verified"]
        else:
            assert remote["final_evidence_verified"] and remote["bench_exit"]["result"]["restored"]
        item, = remote["attended_c02"]["items"]
        if fault in ("review", "vent-review"):
            assert item["review"] and all("dispatch" in flag for flag in item["review"])
        if fault == "reject":
            assert "receipt_sha256" not in item and item["status"] == "failed"
            rejected = item["rejected_samples"]
            assert rejected["sha256"] == hashlib.sha256(base64.b64decode(item["observer"]["log"])).hexdigest()
            assert rejected["recorder"]["version"] == 5 and len(rejected["recorder"]["generations"]) == 3
            assert rejected["trace_sha256"] == evidence.unseal(item["pressure"], item["pressure_sha256"])["trace_sha256"]
            row, = rejected["sessions"]
            assert row["generation"] == 3 and row["rejects"] == [1, 0]
            assert row["shutdown"]["first_rejection_from_open_us"] == 15000
            assert row["shutdown"]["first_rejection_in_print_gap"]
        else:
            assert "rejected_samples" not in item
        if fault == "reject-overlap":
            assert "Disagreement between overlapping peak windows" in remote["attended_c02"]["error"]
        if fault == "reject-mismatch":
            assert "Peak windows differ" in remote["attended_c02"]["error"]
        if fault in ("arm", "missing-arm"):
            assert "arm inventory" in remote["attended_c02"]["error"]
        if fault in ("v3-log", "v4-log", "exit-boot", "exit-active", "wrong-window"):
            assert "invalid pressure summary" in remote["attended_c02"]["error"]
        if fault == "reader-too-short":
            assert "outlast reader" in remote["attended_c02"]["error"]


@pytest.mark.parametrize("rig", ["c02"], indirect=True)
def test_c03_replays_exact_reviewed_c02_and_its_release(powered, pilot, monkeypatch):
    powered.fault = "review"
    code, remote = powered.execute()
    assert code and remote["status"] == "failed"
    with closing(sqlite3.connect(powered.root / "sessions.sqlite")) as db:
        report = json.loads(db.execute("SELECT report FROM sessions WHERE id=?", (powered.key,)).fetchone()[0])
        result = report["attended_c02"]
        item, = result["items"]
        parent = result["parent"]
        boot = parent["pi_boot"]
        prior = dict(commit=pilot.commit, image=local.C01_IMAGE, session=powered.key, grant=parent["grant"],
                     state=firmware.file_sha256(pilot.state), report=digest(report), service=digest(result),
                     receipt=item["receipt_sha256"], replay="8"*64)
        monkeypatch.setattr(local, "C03_PRIOR", prior)
        monkeypatch.setattr(local, "C02_PARENT", None)
        monkeypatch.setattr(local, "C03_PARENT", "d"*40)
        candidate = dict(parent["plan"]["candidate"], commit="9"*40)
        plan = local.app_plan(candidate, "c03")
        # Synthetic dispatch flags are not the owner's two approved cadence flags.
        with pytest.raises(ValueError, match="timing exception"):
            app_qualification.verify_predecessor(db, "next", boot, plan)
        monkeypatch.setattr(local, "C03_PRIOR_FLAGS", tuple(item["review"]))
        app_qualification.verify_predecessor(db, "next", boot, plan)
        with pytest.raises(ValueError, match="immediate reviewed"):
            app_qualification.verify_predecessor(db, "next", "other-boot", plan)
        for field in ("receipt", "service", "state", "grant", "report"):
            with monkeypatch.context() as patch:
                patch.setattr(local, "C03_PRIOR", dict(prior, **{field: "0"*64}))
                with pytest.raises(ValueError):
                    app_qualification.verify_predecessor(db, "next", boot, local.app_plan(candidate, "c03"))
        with pytest.raises(ValueError):
            evidence.verify_single_close(report, prior["state"], c02=True)
        assert db.total_changes == 0


@pytest.mark.parametrize("rig", ["c02"], indirect=True)
def test_active_grant_is_exclusive_and_exact(powered, pilot):
    assert powered.execute()[0] == 0
    req = pilot.last_request
    assert pilot.worker["session_grant"](req) == contract.candidate_grant(req, 1)
    for change in (
            dict(action="attended-2104"), dict(production_service_id=powered.key), dict(c01=req["c02"]),
            dict(attended_confirmation=contract.C01_CONFIRMATION), dict(attended_confirmation=contract.ATTENDED_2104),
            dict(operator=""), dict(pressure_trains=1), dict(attended_c02_id=None),
            dict(c02=dict(req["c02"], released_state="a"*64)), dict(bench_mode=False),
            dict(retest_of_transaction_id=powered.key), dict(attended_2104_id=powered.key)):
        for check in (pilot.worker["session_grant"], contract.check_inhibited_request):
            with pytest.raises(ValueError):
                check(dict(req, **change))
    for change in (dict(attempts=2), dict(pairs=11), dict(requested_hz=21), dict(prior=None), dict(recorder=3),
                   dict(recorder=4), dict(source=contract.V4_SOURCE),
                   dict(reset=dict(count=1)), dict(watchdog_option=None), dict(observers=True)):
        changed = deepcopy(req)
        changed["c02"]["plan"].update(change)
        with pytest.raises(ValueError):
            pilot.worker["session_grant"](changed)
    with pytest.raises(ValueError):
        pilot.worker["session_grant"]({k: v for k, v in req.items() if k != "c02"})
    for other in (dict(c01=True), dict(production_service=True), dict(pressure_trains=1),
                  dict(pressure_freshness=True), dict(inhibited_pair=True)):
        with pytest.raises(ValueError):
            contract.pilot_images([pilot.commit], lambda _: pilot.corrected, pilot.release,
                                  single_candidate=True, c02=True, **other)
    assert not contract.service_image_allowed(contract.C01_IMAGE, c01=True)
    with pytest.raises(ValueError):
        contract.check_pressure_profile(pilot.corrected, 1)


@pytest.fixture
def c01_checkout(pilot, monkeypatch):
    # Recreate the C01 bench policy before the simulated C02 rig is built.
    monkeypatch.setattr(contract, "C01_PARENT", "a"*40)
    monkeypatch.setattr(local, "C01_PARENT", "a"*40)
    monkeypatch.setitem(pilot.worker, "C01_PARENT", "a"*40)


@pytest.mark.usefixtures("c01_checkout")
@pytest.mark.parametrize("rig", ["c02"], indirect=True)
@pytest.mark.parametrize("extra", ["C01_PARENT", "INHIBITED_PARENT"])
def test_simulated_c02_isolates_checkout_pins_and_refuses_mixed_policy(rig, pilot, monkeypatch, extra):
    image = dict(commit=pilot.commit, sha256=contract.C01_IMAGE, build_stamp=contract.C01_STAMP)
    previews = (contract.c02_preview, local.c02_preview, pilot.worker["c02_preview"])
    assert all(preview(image)["admitted"] for preview in previews)
    for module in (contract, local):
        monkeypatch.setattr(module, extra, "e"*40)
    monkeypatch.setitem(pilot.worker, extra, "e"*40)
    assert all(not preview(image)["admitted"] for preview in previews)
    with pytest.raises(ValueError, match="Unexpected inhibited candidate"):
        contract.pilot_images([pilot.commit], lambda _: pilot.corrected, pilot.release,
                              single_candidate=True, c02=True)


@pytest.mark.parametrize("rig", ["c01"], indirect=True)
def test_c02_prior_requires_the_actual_last_closed_c01(rig, pilot, monkeypatch):
    code, remote = rig.execute()
    assert code == 0
    service = remote["production_service"]
    parent = service["parent"]
    boot = parent["pi_boot"]
    state = firmware.file_sha256(pilot.state)
    prior = dict(service=digest(service), state=state, grant=parent["grant"], session=rig.key, commit=pilot.commit)
    # Exercise exactly what the owner persisted before the SSH wrapper returned.
    db = sqlite3.connect(":memory:")
    source = sqlite3.connect(rig.root / "sessions.sqlite")
    source.backup(db)
    source.close()
    saved = json.loads(db.execute("SELECT report FROM sessions WHERE id=?", (rig.key,)).fetchone()[0])
    prior["report"] = digest(saved)
    monkeypatch.setattr(local, "C02_PRIOR", prior)
    # The C01 predecessor stays verifiable after the independent C02 pin replaces it.
    monkeypatch.setattr(local, "C01_PARENT", None)
    monkeypatch.setattr(local, "C02_PARENT", "e"*40)
    c02.verify_predecessor(db, "next", boot)
    with monkeypatch.context() as patch:
        patch.setattr(local, "C02_PRIOR_BUILD", local.SHUTDOWN_REVIEW_BUILD)
        with pytest.raises(ValueError, match="No reviewed C01"):
            c02.verify_predecessor(db, "next", boot)
    for field in prior:
        with monkeypatch.context() as patch:
            patch.setattr(local, "C02_PRIOR", dict(prior, **{field: "stale"}))
            with pytest.raises(ValueError):
                c02.verify_predecessor(db, "next", boot)
    for field, value in (("binding", "other"), ("close_requested", 1), ("state", "recovery-required"),
                         ("boot", "other"), ("id", "old")):
        db.execute("SAVEPOINT trial")
        db.execute(f"UPDATE sessions SET {field}=? WHERE id=?", (value, rig.key))
        with pytest.raises(ValueError):
            c02.verify_predecessor(db, "next", boot)
        db.execute("ROLLBACK TO trial")
    for key in ("service", "release", "restore", "status", "cleanup", "other-field"):
        changed = deepcopy(saved)
        if key == "service":
            changed["production_service"]["items"][0]["receipt_sha256"] = "b"*64
        elif key == "release":
            changed["c01_close"]["safe"] = ""
        elif key == "restore":
            changed["bench_exit"]["result"]["restored"] = False
        elif key == "status":
            changed["status"] = "failed"
        elif key == "other-field":
            changed["operator"] = "changed"
        else:
            changed["postflight"]["processes"] = ["viewer"]
        db.execute("UPDATE sessions SET report=? WHERE id=?", (json.dumps(changed), rig.key))
        with pytest.raises(ValueError, match="Changed C01 journal report"):
            c02.verify_predecessor(db, "next", boot)
        if key != "other-field":
            with monkeypatch.context() as patch:
                patch.setattr(local, "C02_PRIOR", dict(prior, report=digest(changed)))
                with pytest.raises(ValueError):
                    c02.verify_predecessor(db, "next", boot)
    db.execute("UPDATE sessions SET report=? WHERE id=?", (json.dumps(saved), rig.key))
    db.execute("INSERT INTO sessions(id,binding,boot,expires,state,recovery,can_close) "
               "VALUES('intervening-attempt','other',?,0,'closed',0,1)", (boot,))
    with pytest.raises(ValueError):
        c02.verify_predecessor(db, "next", boot)
    db.close()


@pytest.mark.parametrize("rig", ["c02"], indirect=True)
def test_c02_replay_rejects_substitution_even_with_resealed_bytes(powered, pilot):
    _, original = powered.execute()
    final = firmware.file_sha256(pilot.state)
    for fault in ("grant", "history", "probe", "timer", "trace", "resume", "extra", "retry", "release", "reader"):
        remote = deepcopy(original)
        stage = remote["attended_c02"]
        item, = stage["items"]
        raw = evidence.unseal(item["pressure"], item["pressure_sha256"])
        if fault == "grant":
            raw["binding"]["approval"] = "wrong"
        elif fault == "history":
            raw["train"]["results"][1]["metrics"]["wdg_ct"] += 1
        elif fault == "probe":
            raw["probe"]["results"][-1]["metrics"]["actuated"] = 1
        elif fault == "timer":
            raw["train"]["results"][-1]["metrics"]["done"] = 0
        elif fault == "trace":
            raw["trace_sha256"] = "a"*64
        elif fault == "resume":
            raw["confirmed"] = "other"
        elif fault == "retry":
            raw["retry"] = raw["train"]
        elif fault == "extra":
            stage["reset"] = {}
        elif fault == "release":
            remote["c02_close"]["safe"] = ""
        elif fault == "reader":
            item["observer"]["diagnostics"] = "ZXJyb3I="
        if fault not in ("extra", "release", "reader"):
            encoded = json.dumps(raw).encode()
            item.update(pressure=base64.b64encode(encoded).decode(), pressure_sha256=hashlib.sha256(encoded).hexdigest())
            start = raw["binding"]["entry"]
            with pytest.raises(ValueError):
                evidence.verify_item(stage["parent"], item, 1, start)
        with pytest.raises(ValueError):
            evidence.replay(remote, powered.plan, powered.key, remote["operator"], final)


@pytest.mark.parametrize("rig", ["c02"], indirect=True)
@pytest.mark.parametrize("fault", [None, "denied-before", "changed-after", "missing-proof", "swapped"])
def test_timed_c02_wrapper(powered, pilot, tmp_path, monkeypatch, fault):
    from test_inhibited_pair import check_timed_wrapper
    powered.fault = fault
    code, remote = powered.execute()
    check_timed_wrapper(powered, pilot, tmp_path, monkeypatch, fault, code, remote)


@pytest.mark.parametrize("rig", ["c02"], indirect=True)
@pytest.mark.parametrize("fault", ["no-operator", "passive", "stale", "no-pin", "mixed"])
def test_lower_wrapper_refuses_without_contact(rig, pilot, monkeypatch, fault):
    monkeypatch.setattr(firmware, "run_remote_roundtrip", lambda **kw: pytest.fail("unexpected SSH"))
    args = ["--action", "attended-c02", "--bench-mode", "--execute", "--pi-host", "offline.invalid",
            "--candidate-commit", pilot.commit, "--pilot-machine-uuid", pilot.uuid, "--released-tag", "v1.3.1",
            "--attended-c02-id", rig.key, "--c02-state", rig.baseline if fault != "stale" else "0"*64,
            "--attended-confirmation", contract.C01_CONFIRMATION if fault == "passive" else contract.C02_CONFIRMATION]
    if fault != "no-operator":
        args.extend(["--operator", "offline"])
    if fault == "no-pin":
        monkeypatch.setattr(contract, "C02_PARENT", None)
    if fault == "mixed":
        args.extend(["--c01-state", rig.baseline])
    assert firmware.main(args) == 1
    assert not pilot.dispatched
