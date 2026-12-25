"""Read-only Water96 diagnostics. No hardware, live session or deployment."""
import json
import sqlite3
from types import SimpleNamespace

import pytest

from test_operator_print import interrupted_events, pickup_events
from tools import hil_pilot_contract as contract, operator_print as printing, pi_hil_session as hil


@pytest.fixture
def journal():
    db = sqlite3.connect(":memory:")
    db.executescript("""
        CREATE TABLE sessions(id, binding);
        INSERT INTO sessions VALUES ('session', 'binding');
        CREATE TABLE hil_rack_hold_v1(session, binding, clearance);
        INSERT INTO hil_rack_hold_v1 VALUES ('session', 'binding', NULL);
    """)
    yield db
    db.close()


def rows(events):
    return [dict(stage=stage, guard=guard, **fields) for stage, guard, fields in events]


def report(db, steps, **fields):
    trial = dict(status="failed", error="App session revoked", steps=steps, **fields)
    before = json.dumps(trial)
    diagnostic = printing.failure_report(db, "session", "attended-array", trial)
    assert json.dumps(trial) == before
    return diagnostic


def test_first_failure_survives_secondary_error_and_revoke(journal):
    steps = rows(interrupted_events())[:6]
    steps[4]["observed"] = {"connected": True, "observed_at_s": 42}
    steps.append(dict(stage="cleanup_failed", reason="Grip uncertain"))
    result = report(journal, steps)
    assert result["primary_failure"] == contract.IMAGER_TIMEOUT
    assert result["operation"] == "calibration"
    assert result["last_proven_step"] == "cleanup_verified"
    assert result["cleanup"] == "failed" and result["cleanup_failure"] == "Grip uncertain"
    assert result["observation_source"] == "failure"
    assert result["rack_hold"] == "unresolved" and "inspection" in result["intervention"]
    with pytest.raises(hil.HilMachineBusy, match="clearance"):
        hil._require_rack_clear(journal)


def test_returned_and_parked_never_converts_failure_to_success(journal):
    steps = rows(interrupted_events())
    journal.execute("UPDATE hil_rack_hold_v1 SET clearance=?", (hil.hil_digest(steps),))
    result = report(journal, steps)
    assert result["primary_failure"] == contract.IMAGER_TIMEOUT
    assert result["cleanup"] == result["last_proven_step"] == "parked"
    assert result["rack_hold"] == "cleared"
    steps[-1]["reported_xyz"]["X"] += 1
    result = report(journal, steps)
    assert result["last_proven_step"] == "returned" and result["cleanup"] == "verified"
    assert result["rack_hold"] == "unknown"


@pytest.mark.parametrize("legacy", [False, True])
def test_crash_keeps_partial_trace_and_never_promotes_last_log(journal, tmp_path, legacy):
    steps = rows(interrupted_events(legacy=True)) if legacy else rows(pickup_events(True, True))[:5]
    partial = tmp_path / "water96.partial"
    partial.write_bytes(b"unfinished")
    logged = {"pickup_step": "parked", "connected": True, "observed_at_s": 12, "gripper_has_head": False}
    result = report(journal, steps, app_log_path=str(tmp_path / "app.log"), observation={"app": logged})
    assert result["primary_failure"] == (contract.IMAGER_TIMEOUT if legacy else "App session revoked")
    assert result["operation"] == ("calibration" if legacy else "array")
    assert result["last_proven_step"] == ("held" if legacy else "calibrated")
    assert result["cleanup"] == "unverified" and result["rack_hold"] == "unresolved"
    assert result["observation_source"] == "last_status"
    assert result["partial_trace_path"] == str(partial) and partial.read_bytes() == b"unfinished"
    assert not partial.with_suffix(".jsonl").exists()


def test_refusal_and_unknown_observations(journal):
    steps = rows(pickup_events(True, True))[:3]
    steps.append(dict(stage="refused", guard=steps[-1]["guard"], reason="Incomplete status"))
    journal.execute("UPDATE hil_rack_hold_v1 SET clearance=?", (hil.hil_digest(steps),))
    result = report(journal, steps, observation={"app": {"unavailable": "Bad sample"}})
    assert result["operation"] == "pickup" and result["primary_failure"] == "Incomplete status"
    assert result["rack_hold"] == "cleared" and result["observation_source"] == "unknown"
    journal.execute("UPDATE hil_rack_hold_v1 SET binding='different'")
    assert report(journal, steps)["rack_hold"] == "unknown"
    journal.close()
    assert report(journal, steps)["rack_hold"] == "unknown"


def test_crash_uses_only_recent_held_calibration_attempt_as_context(journal):
    steps = rows(pickup_events(True, True))
    attempt = dict(request_id="last", attempt_index=2, generation=36, reason="acknowledged", ack_seen_ns=70)
    observation = dict(app=dict(pickup_step="held", last_imager_attempt=attempt))
    result = report(journal, steps[:4], observation=observation)
    assert result["last_imager_attempt"] == attempt and result["imager_source"] == "last_status"
    assert result["rack_hold"] == "unresolved" and result["cleanup"] == "unverified"
    assert "last_imager_attempt" not in report(journal, steps[:5], observation=observation)
    observation["app"]["pickup_step"] = "prepared"
    assert "last_imager_attempt" not in report(journal, steps[:4], observation=observation)


def test_imager_evidence_is_detached_and_cannot_mask_a_stop():
    source = dict(request_id="last", attempt_index=2, generation=36, reason="edge_timeout",
                  ack_seen_ns=None, print_pressure_psi=0.62)
    machine = SimpleNamespace(pickup_imager_diagnostic=lambda: dict(attempts=[source]))
    stored = printing.imager_observation(machine)
    assert stored == dict(attempts=[source])
    source["print_pressure_psi"] = float("nan")
    assert stored["attempts"][0]["print_pressure_psi"] == 0.62
    assert printing.imager_observation(machine)["unavailable"]
    machine.pickup_imager_diagnostic = lambda: 1 / 0
    assert printing.imager_observation(machine)["unavailable"] == "ZeroDivisionError"
    assert printing.imager_observation(object()) == {}


def test_imager_retains_separate_status_chunks_around_trigger_and_at_failure():
    # The missing edge may be reported a second after the trigger. Keeping
    # only the latest raw status would lose the change in both counters.
    history = [dict(monotonic_ns=i, Current_command=95, **(
        dict(Flashes=81, Ext_counter=83 + int(i > 25)) if i % 2
        else dict(Pressure_P=2170, drop_remain=0))) for i in range(100)]
    machine = SimpleNamespace(status_history=history, _transport_epoch=8,
        pickup_imager_diagnostic=lambda: dict(attempts=[dict(request_id="r", attempt_index=1, generation=5,
                                                            trigger_high_ns=26, reason="edge_timeout")]))
    snapshot = printing.imager_observation(machine)
    samples = snapshot["status"]
    assert snapshot["transport_epoch"] == 8
    assert len(samples) < len(history) and samples[-2:] == history[-2:]
    assert history[25] in samples and history[26] in samples and history[27] in samples
    assert all(a["monotonic_ns"] < b["monotonic_ns"] for a, b in zip(samples, samples[1:]))
    assert all(("Flashes" in sample) != ("Pressure_P" in sample) for sample in samples)
    incomplete = snapshot["attempts"][0]
    incomplete.update(reason="trigger_high_error", started_ns=26, trigger_high_ns=None)
    machine._last_reset_report = dict(boot_count=17)
    machine.pickup_imager_diagnostic = lambda: dict(attempts=[incomplete])
    uncertain = printing.imager_observation(machine)
    assert uncertain["status"] == samples and uncertain["last_reset_boot_count"] == 17
    assert uncertain["attempts"][0]["trigger_high_ns"] is None
    machine.status_history = [None]
    assert printing.imager_observation(machine)["attempts"][0]["reason"] == "trigger_high_error"


def test_group_cleanup_cannot_replace_initial_process_error(journal):
    trial = dict(status="failed", error="App group still active")
    journal.execute("DELETE FROM hil_rack_hold_v1")
    result = printing.failure_report(journal, "session", "attended-print", trial,
                                     cleanup_unverified=True, interrupted="App exited unexpectedly")
    assert result["primary_failure"] == "App exited unexpectedly"
    assert result["cleanup"] == "failed" and result["cleanup_failure"] == trial["error"]
    assert result["rack_hold"] == "none" and result["last_proven_step"] is None
    assert result["observation_source"] == "unknown"
    assert report(journal, rows(pickup_events(True, True))[:3])["rack_hold"] == "unknown"
    journal.execute("INSERT INTO hil_rack_hold_v1 VALUES ('other', 'different', NULL)")
    assert report(journal, [])["rack_hold"] == "unknown"


def test_model_observation_is_bounded_and_never_reads_a_camera_worker(monkeypatch):
    from tools.virtual_workflows import array_status

    def sample(context):
        return dict(connected=context.connected, paused=True, gripper_has_head=True,
                    loaded_array={"completed_well_count": 41}, array_state="paused")
    monkeypatch.setattr(array_status, "snapshot", sample)
    model = SimpleNamespace(current_command_num=35, current_print_pressure=1.5, gripper_open=False,
        get_position_telemetry_snapshot=lambda: dict(trust_epoch=3, axes={
            "X": dict(value=41, age_ms=2.0), "Y": dict(value=0, age_ms=None), "Z": dict(value=12, age_ms=5.0)}))
    machine = SimpleNamespace(droplet_camera=SimpleNamespace(camera=object()),
        get_droplet_capture_state=lambda: pytest.fail("camera worker lock"),
        get_active_command_snapshot=lambda number: dict(command_type="DISPENSE", command_number=number))
    context = SimpleNamespace(connected=True, machine=machine, model=SimpleNamespace(machine_model=model))
    observed = printing.app_observation(context, compact=True)
    assert observed["command_type"] == "DISPENSE" and observed["current_command_num"] == 35
    assert observed["trust_epoch"] == 3 and observed["reported_xyz"] == {"X": 41, "Y": None, "Z": 12}
    assert observed["print_pressure_psi"] == 1.5 and observed["refuel_pressure_psi"] is None
    assert observed["gripper_open"] is False and observed["camera_started"] is True
    assert observed["paused"] and observed["loaded_array"]["completed_well_count"] == 41
    assert observed["observed_at_s"] > 0
    context.connected = False
    assert printing.app_observation(context, compact=True).get("current_command_num") is None
    context.connected = True
    model.current_print_pressure = float("nan")
    assert printing.app_observation(context, compact=True)["unavailable"]
    monkeypatch.setattr(array_status, "snapshot", lambda _: dict(debug="x" * 5000))
    assert printing.app_observation(context, compact=True)["unavailable"]
    monkeypatch.setattr(array_status, "snapshot", lambda _: 1 / 0)
    assert printing.app_observation(context, compact=True)["unavailable"] == "ZeroDivisionError"
