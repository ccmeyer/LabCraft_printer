"""Run the real C02 supervisors, owner and collector against fake LC-001 devices."""
from copy import deepcopy
import json
from pathlib import Path
import sqlite3
import subprocess

import pytest

from test_inhibited_pair import bench, contract, evidence, firmware, local, pilot, rig
from tests.fakes.diagnostic_qualification import _pressure
from tools import attended_pressure
from tools.qualification.hil import c02
from tools.qualification.hil.batch import digest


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


@pytest.mark.parametrize("rig", ["c02"], indirect=True)
@pytest.mark.parametrize("fault,writes", [
    ("missing-prior", 0), ("no-reader", 0), ("lost-contact", 1), ("bad-probe", 1),
    ("wrong-image", 2), ("uncertain-write", 2), ("restart", 2), ("watchdog", 2), ("revoked", 2),
    ("trace", 3), ("truncate", 3), ("review", 3), ("release-failure", 3),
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
        if fault == "review":
            assert remote["attended_c02"]["items"][0]["review"]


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
    for change in (dict(attempts=2), dict(pairs=11), dict(requested_hz=21), dict(prior=None),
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


@pytest.mark.parametrize("rig", ["c01"], indirect=True)
def test_c02_prior_requires_the_actual_last_closed_c01(rig, pilot, monkeypatch):
    code, remote = rig.execute()
    assert code == 0
    service = remote["production_service"]
    parent = service["parent"]
    boot = parent["pi_boot"]
    state = firmware.file_sha256(pilot.state)
    prior = dict(service=digest(service), state=state, grant=parent["grant"], session=rig.key, commit=pilot.commit)
    monkeypatch.setattr(local, "C02_PRIOR", prior)
    # Exercise exactly what the owner persisted before the SSH wrapper returned.
    db = sqlite3.connect(":memory:")
    source = sqlite3.connect(rig.root / "sessions.sqlite")
    source.backup(db)
    source.close()
    c02.verify_predecessor(db, "next", boot)
    for field, value in (("binding", "other"), ("close_requested", 1), ("state", "recovery-required"),
                         ("boot", "other"), ("id", "old")):
        db.execute("SAVEPOINT trial")
        db.execute(f"UPDATE sessions SET {field}=? WHERE id=?", (value, rig.key))
        with pytest.raises(ValueError):
            c02.verify_predecessor(db, "next", boot)
        db.execute("ROLLBACK TO trial")
    for key in ("service", "release", "restore", "status", "cleanup"):
        changed = deepcopy(remote)
        if key == "service":
            changed["production_service"]["items"][0]["receipt_sha256"] = "b"*64
        elif key == "release":
            changed["c01_close"]["safe"] = ""
        elif key == "restore":
            changed["bench_exit"]["result"]["restored"] = False
        elif key == "status":
            changed["status"] = "failed"
        else:
            changed["postflight"]["processes"] = ["viewer"]
        db.execute("UPDATE sessions SET report=? WHERE id=?", (json.dumps(changed), rig.key))
        with pytest.raises(ValueError):
            c02.verify_predecessor(db, "next", boot)
    db.execute("UPDATE sessions SET report=? WHERE id=?", (json.dumps(remote), rig.key))
    db.execute("INSERT INTO sessions(id,binding,boot,expires,state,recovery,can_close) "
               "VALUES('intervening-attempt','other',?,0,'closed',0,1)", (boot,))
    with pytest.raises(ValueError):
        c02.verify_predecessor(db, "next", boot)
    db.close()


@pytest.mark.parametrize("rig", ["c02"], indirect=True)
def test_c02_replay_rejects_substitution_even_with_resealed_bytes(powered, pilot):
    import base64
    import hashlib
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
