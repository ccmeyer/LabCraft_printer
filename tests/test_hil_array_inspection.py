"""Release-only inspection after an interrupted Water96 calibration. Disposable SQLite journals."""

import hashlib
import json
import os
from types import SimpleNamespace
from uuid import uuid4

import pytest

from test_operator_print import pickup_events
from tools import hil_pilot_contract as contract, operator_print, pi_hil_session as hil, service_motion


@pytest.fixture
def stopped(tmp_path, monkeypatch):
    session, recovery = str(uuid4()), str(uuid4())
    tick = [40.]
    monkeypatch.setattr(hil, "hil_clock", lambda: tick[0])
    monkeypatch.setattr(hil, "hil_boot_id", lambda: "boot")
    monkeypatch.setattr(os, "getppid", os.getpid)
    candidate = ["a" * 40, contract.PRINT_IMAGE]
    release = [contract.INHIBITED_TAG_COMMIT, contract.INHIBITED_RELEASE]
    common = dict(boot="boot", clock=hil.hil_clock, duration=900, reserve=400,
                  recovery_binding={"release": release})
    grant = dict(request={"action": "attended-array"}, candidates=[candidate], max_attempts=1, restore_on_close=True)
    with hil.PiHilSession.open(tmp_path, session, grant, **common) as owner:
        db = owner.conn
        stage = dict(role="candidate-1", status="passed", pi_boot_id="boot", artifact_sha256=candidate[1],
                     safe_validation=dict(status="passed", profile="SAFE", result_count=30, run_id=7),
                     rom_identity=dict(serial="STM32FxSTM32", usb_path="3-1", policy=contract.LC001_WIRED_POLICY,
                                       predecessor_sha256=release[1], devnum=10))
        owner.execute("candidate-1", "candidate", candidate, lambda: stage, timeout_s=340)
        with db:
            db.execute("INSERT INTO dfu_permits VALUES(?,?,?,?,?,1,1,'STM32FxSTM32','3-1')",
                       (session, "candidate-1", "spent", "candidate", candidate[1]))
            db.execute("INSERT INTO lc001_readbacks VALUES(?,?,?,?,10,NULL)",
                       (session, "candidate-1", release[1], release[1]))
        service_motion.open_gate(db, session, 7, "array-fixture", 120)
        nonce, = db.execute("SELECT nonce FROM motion_2019_gates").fetchone()
        service_motion.answer_gate(db, session, 7, "array-fixture", nonce, True)
        authorization = tmp_path / "authorization"
        authorization.write_bytes(b"fake")
        args = (session, "token", os.getpid())
        operator_print.register(db, *args, authorization, "attended-array")
        operator_print.claim(db, *args, os.getpid(), authorization, "attended-array")
        for name, guard, fields in pickup_events(True, True):
            operator_print.record_pickup(db, session, name, guard, calibration=True, printing=True, **fields)
            if name == "held":
                break
        guard["failure"] = "Water96 pickup stopped: unacknowledged imager trigger"
        guard["calibration"].update(triggers=89, droplets=85)
        operator_print.record_pickup(db, session, "failed", guard, calibration=True, printing=True, reason=guard["failure"])
        hil.hil_request_close(tmp_path, session)
        report = dict(transaction_id=session, windows_transaction_id=session, status="failed", action="attended-array",
                      stages=[dict(stage, source_commit=candidate[0])], lease=dict(pi_boot_id="boot", expires_at_boottime_s=owner.expires),
                      print_fixture=service_motion.gate_receipt(db, session, "array-fixture"),
                      operator_array=dict(status="failed", steps=operator_print.pickup_steps(db, session)),
                      final_firmware_role="development", firmware_state_after=dict(role="development"),
                      failure="Rack clearance unresolved. Stop for operator inspection before reset or recovery.")
        digest = hashlib.sha256((json.dumps(report, sort_keys=True, indent=2) + "\n").encode()).hexdigest()
        report["report_sha256"] = digest
        owner.finish(report, verified=False)
    proof = hil.hil_rack_inspection(session, hil.hil_digest(grant), digest, recovery)
    request = dict(action="restore-released", motion_recovery=True, bench_mode=True, operator="Test operator",
                   machine_uuid=contract.LC001_MACHINE_UUID, pilot_target_policy=contract.LC001_WIRED_POLICY,
                   windows_transaction_id=recovery, rack_inspection=proof, recovery_of=session,
                   expected_commit=candidate[0], development_artifact_sha256=candidate[1],
                   released_tag="v1.3.1", released_tag_commit=release[0], released_artifact_sha256=release[1],
                   attended_confirmation=contract.ARRAY_RECOVERY)
    new_grant = dict(grant, request=request)

    def inspect(**kwargs):
        options = dict(common, recovery_only=True, rack_inspection=proof)
        return hil.PiHilSession.open(tmp_path, recovery, new_grant, **{**options, **kwargs})

    return SimpleNamespace(inspect=inspect, session=session, recovery=recovery, request=request, proof=proof,
                           report=report, release=release, candidate=candidate, tick=tick)


def test_inspection_admits_release_only_after_preflight(stopped, tmp_path):
    with stopped.inspect() as owner:
        with pytest.raises(hil.HilMachineBusy, match="Rack clearance"):
            hil._require_rack_clear(owner.conn)
        with pytest.raises(RuntimeError, match="recovery-only"):
            owner.execute("candidate-1", "candidate", stopped.candidate, pytest.fail, timeout_s=1)
        owner.execute("close", "restore", stopped.release, lambda: dict(status="passed"), timeout_s=340)
        clearance, = owner.conn.execute("SELECT clearance FROM hil_rack_hold_v1").fetchone()
        assert hil.hil_digest(owner.rack_inspection) == clearance
        owner.finish(dict(status="passed", final_firmware_role="released", final_evidence_verified=True), verified=True)
    old = hil.hil_lookup(tmp_path, stopped.session)
    assert old["state"] == "reconciled" and old["report"] == stopped.report
    hil.hil_require_bench_release(tmp_path / "sessions.sqlite", stopped.session, stopped.recovery)
    hil.hil_require_idle(tmp_path)
    with pytest.raises(RuntimeError, match="already"):
        with stopped.inspect():
            pytest.fail("Reused inspection")


@pytest.mark.parametrize("field", ["session", "binding", "report_sha256", "confirmation", "recovery"])
def test_approval_is_bound_to_both_sessions_and_report(stopped, tmp_path, field):
    stopped.proof[field] = "changed"
    with pytest.raises(hil.HilMachineBusy, match="inspection"):
        with stopped.inspect():
            pytest.fail("accepted changed physical clearance")
    assert hil.hil_lookup(tmp_path, stopped.recovery)["state"] == "unknown"


@pytest.mark.parametrize("options", [dict(boot="new-boot"), dict(recovery_only=False), dict(rack_inspection=None)])
def test_ordinary_or_different_owner_cannot_claim_inspection(stopped, options):
    with pytest.raises(hil.HilMachineBusy):
        with stopped.inspect(**options):
            pytest.fail("wrong recovery scope")


@pytest.mark.parametrize("fault", [
    "UPDATE sessions SET close_requested=0 WHERE state='recovery-required'",
    "UPDATE sessions SET binding='changed' WHERE state='open'",
    "UPDATE sessions SET report='{}' WHERE state='recovery-required'",
    "UPDATE operator_pickup_v1 SET steps='[]'",
    "UPDATE motion_2019_gates SET answer='denied'",
    "UPDATE operator_print_apps SET claimed=0",
    "UPDATE dfu_permits SET used=0",
    "UPDATE requests SET receipt='{}'",
    "second-request",
    "UPDATE lc001_readbacks SET observed='changed'",
    "UPDATE hil_rack_hold_v1 SET binding='changed'",
    "INSERT INTO hil_rack_hold_v1 VALUES('other','binding',NULL)",
    "expire", "revoke",
])
def test_recheck_before_release_preserves_hold(stopped, tmp_path, fault):
    with stopped.inspect() as owner:
        if fault == "expire":
            stopped.tick[0] = owner.expires - owner.reserve
        elif fault == "revoke":
            hil.hil_request_close(tmp_path, owner.id)
        else:
            with owner.conn:
                if fault == "second-request":
                    owner.conn.execute("INSERT INTO requests VALUES(?,'close','restore','test','started',NULL,1,NULL)",
                                       (stopped.session,))
                else:
                    owner.conn.execute(fault)
        with pytest.raises(hil.HilMachineBusy):
            owner.execute("close", "restore", owner.release, pytest.fail, timeout_s=340)
        assert owner.rack_inspection is None
        assert owner.conn.execute("SELECT clearance FROM hil_rack_hold_v1 WHERE session=?",
                                  (stopped.session,)).fetchone() == (None,)
        owner.finish(dict(status="failed"), verified=True)
    assert hil.hil_lookup(tmp_path, stopped.recovery)["requests"] == []
    with pytest.raises(hil.HilMachineBusy, match="Rack clearance"):
        hil.hil_require_idle(tmp_path)


def test_failed_dispatch_blocks_reuse_even_by_generic_recovery(stopped, tmp_path):
    with stopped.inspect() as owner:
        def dispatch():
            with pytest.raises(hil.HilMachineBusy, match="inspection"):
                owner.dfu_permit("close", tmp_path / "fake", owner.release[1], strict=True)
            owner.dfu_permit("close", tmp_path / "fake", owner.release[1], strict=True, lc001_wired=True,
                             motion_predecessor=stopped.candidate[1])
            return dict(status="failed")

        owner.execute("close", "restore", owner.release, dispatch, timeout_s=340)
        with pytest.raises(hil.HilMachineBusy, match="unverified"):
            owner.finish(dict(status="failed"), verified=True)
        owner.finish(dict(status="failed"), verified=False)
    assert hil.hil_lookup(tmp_path, stopped.session)["report"] == stopped.report
    generic = dict(candidates=[], max_attempts=0, restore_on_close=True)
    with pytest.raises(hil.HilMachineBusy, match="Unfinished inspected"):
        with hil.PiHilSession.open(tmp_path, str(uuid4()), generic, boot="boot", clock=hil.hil_clock,
                                   duration=900, reserve=400, recovery_only=True, recovery_binding={"release": stopped.release}):
            pytest.fail("admitted recovery after failed inspection")
