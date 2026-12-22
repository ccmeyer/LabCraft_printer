"""Offline contracts for the HIL-8E.2 C03/C04 pair. No physical peers."""
from contextlib import closing
from copy import deepcopy
import json
import os
from pathlib import Path
import shutil
import sqlite3
from uuid import uuid4

import pytest

from tests.fakes import powered_pair as fake
from tools import hil_pilot_contract as contract, pi_hil_session as hil
from tools.qualification.hil import batch, batch_evidence as proof, batch_simulation as sim, powered


def read(result):
    folder = Path(result["folder"])
    return folder, json.loads((folder / "session.json").read_bytes())


@pytest.fixture(scope="module", params=batch.POWERED_PROFILES)
def pair(request):
    result = sim.simulate_session(request.param)
    assert result["status"] == "passed", result
    return read(result)


def test_v4_pair_is_offline_and_cannot_mix_predecessors(monkeypatch):
    bound = batch.grant(batch.POWERED_V2, str(uuid4()), 0)
    plan = bound["plan"]
    assert plan["recorder"] == 4 and plan["reviewed_source"] == contract.V4_SOURCE
    assert (plan["image"], plan["stamp"]) == contract.SHUTDOWN_REVIEW_BUILD
    assert not plan["admitted"] and not plan["standalone"] and plan["authority"] == "offline only"
    assert plan["items"] == batch.preview(batch.POWERED)["items"]
    assert batch.reserve(bound, "install") == 2040
    for item in plan["items"]:
        with pytest.raises(ValueError):
            contract.app_pressure_preview(item["action"], plan["image"])
    for edit in (dict(admitted=True), dict(recorder=3), dict(profile=batch.POWERED),
                 dict(stamp=powered.STAMP), dict(image=contract.POWERED_REVIEW_IMAGE)):
        with pytest.raises(ValueError, match="Changed session plan"):
            batch.validate(dict(bound, plan=dict(plan, **edit)))
    monkeypatch.setattr(contract, "SHUTDOWN_REVIEW_BUILD", ("0"*64, plan["stamp"]))
    with pytest.raises(ValueError, match="identity"):
        batch.preview(batch.POWERED_V2)


def test_frozen_profiles_and_no_standalone_authority(monkeypatch):
    plan = batch.preview(batch.POWERED)
    image = contract.POWERED_REVIEW_IMAGE
    assert not plan["admitted"] and plan["authority"] == "offline only"
    assert plan["image"] == image and plan["recorder"] == 3
    assert [item["commands"] for item in plan["items"]] == [15, 10]
    assert [item["stage_budget_s"] for item in plan["items"]] == [213, 114]
    assert not contract.service_image_allowed(image) and not contract.peak_recorder(image)
    assert not contract.inhibited_plan(dict(sha256=image, build_stamp=powered.STAMP))["admitted"]
    assert contract.reserved_pair_image(image)
    for row in plan["items"]:
        with pytest.raises(ValueError):
            contract.app_pressure_preview(row["action"], image)
    # Exercise the generic filters with a stand-in, without tracking a diagnostic binary.
    import hashlib
    monkeypatch.setattr(contract, "POWERED_REVIEW_IMAGE", hashlib.sha256(b"candidate").hexdigest())
    monkeypatch.setattr(contract, "pilot_build_stamp", lambda b: b.decode())
    for opts in ({}, {"pressure_freshness": True}, {"production_service": True},
                 {"inhibited_pair": True, "production_service": True}, {"pressure_trains": 1},
                 {"pressure_trains": 1, "reduced_home": True}, {"pressure_trains": 1, "staged_home": "print"}):
        with pytest.raises(ValueError):
            contract.pilot_images(["a"*40], lambda _: b"candidate", b"release", single_candidate=True, **opts)


@pytest.mark.parametrize("key,value", [
    ("admitted", True), ("fixture", "open air"), ("image", contract.INHIBITED_IMAGE),
    ("stamp", contract.HIL6E_V3_STAMP), ("pairs", 201), ("max_resets", 2),
    ("reset", "warm"), ("handoff_s", 61), ("app_s", 341), ("witness_s", 171),
    ("reserve_s", 599), ("operator", "previous"), ("sequence", None),
])
def test_recompute_approval(key, value):
    bound = batch.grant(batch.POWERED, str(uuid4()), 0)
    if key == "operator":
        bound[key] = value
    elif key == "sequence":
        bound["plan"]["items"].reverse()
    else:
        bound["plan"][key] = value
    with pytest.raises(ValueError):
        batch.validate(bound)


def test_suffix_reader_and_app_deadlines(tmp_path, monkeypatch):
    now = [0.]
    bound = batch.grant(batch.POWERED, str(uuid4()), now[0])
    with hil.PiHilSession.open(tmp_path, bound["session"], bound, boot=bound["boot"], clock=lambda: now[0],
                               duration=2700, reserve=600, recovery_binding={"release": batch.RELEASE}) as owner:
        batch.initialize(owner)
        for stage, remaining in zip(("install", "item-1", "handoff", "reset-only", "item-2"),
                                    (2040, 1650, 1050, 990, 600), strict=True):
            assert batch.reserve(bound, stage) == remaining
            batch.check_owner(owner.conn, bound, 2100 - remaining, remaining)
            with pytest.raises(ValueError):
                batch.check_owner(owner.conn, bound, 2100 - remaining + .001, remaining)
        for remaining in (990, 600):
            powered.check_capture(bound["plan"], 0, 1000 - remaining, remaining)
            with pytest.raises(ValueError):
                powered.check_capture(bound["plan"], 0, 1000 - remaining + .001, remaining)
        start = owner.execute("candidate-1", "candidate", bound["candidates"][0],
                              lambda: dict(status="passed", boot=1), timeout_s=390)
        claim = batch.binding(bound, "item-1", 1, start)
        monkeypatch.setattr(batch.os, "getppid", os.getpid)
        token = batch.issue(owner, bound, claim, os.getpid(), start)
        permit = batch.Permit(owner.conn, bound, claim, token, owner.clock)
        for tick in range(2, 340, 2):
            now[0] = tick
            batch.heartbeat(owner, claim)
        now[0] = 339.999
        permit.check()
        now[0] = 340
        batch.heartbeat(owner, claim)
        with pytest.raises(ValueError, match="runtime"):
            permit.write(lambda: pytest.fail("late write"))


def test_witness_and_independent_replay(pair):
    folder, result = pair
    assert proof.replay_session(folder)["status"] == "passed"
    assert result["installation"]["option"]["wdg_sw"] == 1
    for i, (start, item) in enumerate(zip((result["installation"], result["reset"]), result["items"]), 1):
        witness = item["witness"]
        assert start["safe"]["summary"]["passed"] == witness["safe"]["summary"]["passed"] == 30
        assert start["safe"]["startup_reset_report"]["reset_cause"] == 2
        assert witness["safe"]["startup_reset_report"] is None
        assert witness["window"]["run"] == item["runs"][2]
        assert witness["worker"] > 0 and witness["drain_ms"] >= 1100
        version = result["grant"]["plan"]["recorder"]
        data = (folder / f"item-{i}" / "pressure-performance.log").read_bytes()
        assert data.count(f"begin v={version} ".encode()) == 3
        if version == 4:
            recorder = item["assessment"]["recorder"]
            assert recorder["version"] == version and recorder["bytes"] == len(data)
            assert [r["visits"] for r in recorder["generations"]] == [12, 12, 12]
            assert [r["run"] for r in recorder["generations"]] == item["runs"]
            assert len(item["assessment"]["peak_windows"]) == (0 if i == 1 else 3)
    assert result["recovery"]["independent_status"]["access"] == "released"


@pytest.mark.parametrize("fault", [
    "stale", "unchanged", "missing", "too-late", "sequence", "foreign", "reversed",
    "nonambient", "motion", "active", "pending", "pause", "depth", "count", "layout",
])
def test_post_vent_status_refuses_bad_windows(pair, fault):
    _, report = pair
    item = report["items"][0]
    window = deepcopy(item["witness"]["window"])
    frames = window["frames"]
    if fault == "stale":
        frames[0]["ages_us"][1] = 20001
    elif fault == "unchanged":
        frames[2]["conversions"][0] = frames[0]["conversions"][0]
    elif fault == "missing":
        frames.pop()
    elif fault == "too-late":
        window["start"] = window["hello"] + 1
    elif fault == "sequence":
        frames[2]["at"] = frames[0]["at"]
    elif fault == "foreign":
        window["run"] += 1
    elif fault == "reversed":
        frames[0]["payload"] = frames[1]["payload"]
    elif fault == "layout":
        frames[1]["payload"] += "0000"
    else:
        # Mutate actual wire fields, leaving the other half and timestamps intact.
        tag = dict(nonambient=0x12, motion=0x23, active=0x40, pending=0x31,
                   pause=0x57, depth=0x50, count=0x30)[fault]
        row = frames[int(tag in (0x23, 0x40))]
        raw = bytearray.fromhex(row["payload"])
        offset = 1
        while raw[offset] != tag:
            offset += 2 + raw[offset+1]
        raw[offset+2] ^= 0x7f
        row["payload"] = raw.hex()
    with pytest.raises(ValueError):
        powered.check_window(window, item["runs"][2], item["boot"], 1)


@pytest.mark.parametrize("field", ["standstill", "switches_released", "drives_idle", "clear",
                                    "valves_closed", "work_pending", "fault", "pressure", "at",
                                    "boot", "conversions", "fixture", "predecessor"])
def test_stale_or_unknown_clearance(pair, field):
    _, report = pair
    reset = report["reset"]
    evidence = deepcopy(reset["clearance"])
    evidence[field] = {"pressure": [1638, 1683], "at": reset["pulse"] - .021,
                       "conversions": [5, 5]}.get(field, None)
    with pytest.raises(ValueError):
        powered.check_clearance(evidence, report["items"][0], reset["pulse"], reset["boot"] - 1)


@pytest.mark.parametrize("name", ["item-1/entry.json", "item-2/witness.json", "release.json",
                                  "item-1/events.jsonl", "item-2/pressure-performance.log", "worker"])
def test_raw_evidence_and_worker_binding(pair, tmp_path, name):
    folder, _ = pair
    copy = tmp_path / "copy"
    shutil.copytree(folder, copy)
    if name == "worker":
        with closing(sqlite3.connect(copy / "sessions.sqlite")) as db, db:
            db.execute("UPDATE simulated_work_v1 SET worker=worker+1 WHERE step='item-1'")
    else:
        with (copy / name).open("ab") as stream:
            stream.write(b" ")
    assert proof.replay_session(copy)["status"] == "failed"


@pytest.mark.parametrize("fault", ["options", "entry-boot", "app-link", "observer", "vent", "review",
                                   "revoke", "late-file", "fixture", "lost-pulse", "second-boot", "restore"])
def test_interruption_stops_progress_and_preserves_custody(monkeypatch, pair, fault):
    # Reuse the successful app trace for fault placement. The pair fixture above
    # exercises fresh Qt workers. Here the real journal still issues and spends each token.
    original, _ = pair
    bench = fake.PoweredBench

    def replay_child(owner, bound, device, target, claim, start):
        token = batch.issue(owner, bound, claim, os.getpid(), start)
        with monkeypatch.context() as local:
            local.setattr(batch.os, "getppid", os.getpid)
            permit = batch.Permit(owner.conn, bound, claim, token, owner.clock)
            if fault == "app-link":
                hil.hil_request_close(target.parent, owner.id)
            events = (original / claim["step"] / "events.jsonl").read_bytes().split(b"\n", 1)[1]
            with (target / "events.jsonl").open("xb") as stream:
                stream.write(json.dumps(claim).encode() + b"\n")
                permit.write(lambda: stream.write(events))
        return os.getpid()

    monkeypatch.setattr(sim, "_child", replay_child)
    install, entry, drain = bench.installation, bench.entry, bench.drain
    spend, start, restore = batch.Permit.spend_reset, bench.start, bench.restore
    active = []

    def options(device):
        active.append(device)
        baseline, sample = install(device)
        if fault == "options":
            sample["samples"][1] = "00"*16
        return baseline, sample

    def startup(device, index, extra):
        result = entry(device, index, extra)
        if fault == ("entry-boot" if index == 1 else "second-boot"):
            result["safe"]["startup_reset_report"]["recovery_boot"] = 1
        return result

    def damage(device, index, claim, events):
        if fault == "observer":
            device.observer.write_bytes(b"")
        result = drain(device, index, claim, events)
        if fault == "vent":
            result["window"]["frames"][0]["ages_us"][0] = 20001
        if fault == "review":
            path = device.folder / "item-1/pressure-performance.log"
            path.write_bytes(path.read_bytes().replace(b"heap=15200 minimum=14000", b"heap=15200 minimum=11999"))
        return result

    def revoke(permit):
        spend(permit)
        device, = active
        if fault == "revoke":
            hil.hil_request_close(device.folder, device.owner.id)
        if fault == "late-file":
            (device.folder / "item-1/witness.json").write_bytes(b"{}")
        if fault == "fixture":
            device.stationary = False

    def pulse(device, bound, index, **kwargs):
        result = start(device, bound, index, **kwargs)
        if index == 2 and fault == "lost-pulse":
            raise RuntimeError("reset reply lost")
        return result

    def close(device, bound):
        result = restore(device, bound)
        if fault == "restore":
            result["independent_status"]["processes"] = 1
        return result

    monkeypatch.setattr(bench, "installation", options)
    monkeypatch.setattr(bench, "entry", startup)
    monkeypatch.setattr(bench, "drain", damage)
    monkeypatch.setattr(batch.Permit, "spend_reset", revoke)
    monkeypatch.setattr(bench, "start", pulse)
    monkeypatch.setattr(bench, "restore", close)
    result = sim.simulate_session(pair[1]["grant"]["plan"]["profile"])
    folder, report = read(result)
    original = hil.hil_lookup(folder, report["grant"]["session"])
    assert result["status"] == "failed" and result["stop"], result
    assert result["resets"] == int(fault in ("second-boot", "lost-pulse", "restore")), result
    if fault != "restore":
        assert result["items"][1] == "skipped", result
    if fault in ("vent", "observer", "fixture", "options", "app-link", "restore",
                 "entry-boot", "second-boot", "lost-pulse"):
        assert original["state"] == "recovery-required" and result["recovery"] == "unverified", result
        assert result["downloads"] == (0 if fault == "options" else 2 if fault == "restore" else 1)
    else:
        assert original["state"] == "closed" and result["recovery"] == "passed", result
    if fault == "restore":
        assert "Unverified independent final status" in report["stop"]
        assert result["items"] == ["passed", "passed"]
    if fault == "review":
        assert result["items"] == ["review", "skipped"]
    if fault in ("revoke", "late-file", "fixture", "lost-pulse"):
        assert report["reset"]["status"] == "uncertain"
        with closing(sqlite3.connect(folder / "sessions.sqlite")) as db:
            assert db.execute("SELECT state FROM simulated_work_v1 WHERE step='reset-only'").fetchall() == [("spent",)]
    assert proof.replay_session(folder)["status"] == "failed"


@pytest.mark.parametrize("change", ["witness", "drain", "app", "swapped-reader", "fixture", "timeout",
                                    "missing-ack", "late-handoff", "expiry", "stale-boot"])
def test_independent_policy_rejects_even_resealed_changes(pair, change):
    _, original = pair
    report = deepcopy(original)
    bound = report["grant"]
    first = report["items"][0]
    start = report["installation"]
    witness = first["witness"]
    reset = report["reset"]
    if change in ("late-handoff", "stale-boot"):
        if change == "late-handoff":
            reset["pulse"] = witness["closed"] + 60.001
        else:
            reset["safe"]["startup_reset_report"]["boot_count"] -= 1
        with pytest.raises(ValueError):
            powered.check_entry(bound, reset, 2, first)
        return
    if change == "expiry":
        start["reader"]["entry"] = start["reader"]["opened"] + 390.001
        with pytest.raises(ValueError):
            powered.check_entry(bound, start, 1, None)
        return
    if change == "witness":
        witness["witness_started"] = witness["safe_closed"] - 170.001
    elif change == "drain":
        witness["app_closed"] = witness["witness_started"] - 1.099
    elif change == "app":
        witness["app_started"] = witness["app_closed"] - 340.001
    elif change == "swapped-reader":
        witness["reader"] = reset["reader"]
    elif change == "fixture":
        witness["observation"] = "unavailable"
    elif change == "timeout":
        witness["safe"]["host_checks"][-1]["details"]["effective_timeout_ms"] += 1
    elif change == "missing-ack":
        witness["safe"]["host_checks"].pop(1)
    from tools.pressure_performance_log import verify
    plan = bound["plan"]
    build = (plan["image"], plan["stamp"]) if plan["recorder"] == 4 else None
    sessions = verify(pair[0] / "item-1/pressure-performance.log", first["runs"],
                      app_pairs=0, recorder_version=plan["recorder"], recorder_build=build)["sessions"]
    assert powered.check_collector(original["items"][0]["witness"]["safe"]) == 138
    with pytest.raises(ValueError):
        powered.check_witness(bound, start, witness, 1, sessions)
