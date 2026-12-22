"""D01–D03 exercise the app, offline peer and replay without a printer."""

import json
import subprocess
import sys

import pytest

from tools.qualification.hil import attended, dry, dry_checks, dry_exit, simulation


@pytest.mark.parametrize("first_pressure", [True, False])
def test_working_hold_uses_two_alternating_slots(first_pressure):
    from tools.qualification.hil.dry_cadence import WorkingHoldCadence
    hold = WorkingHoldCadence()
    # Include two observed long host intervals. Their same-stream gaps
    # remain inside two slots. A peak on the combined stream stays visible.
    for i, ns in enumerate((0, 88_500_520, 134_000_000, 221_945_335, 304_000_000)):
        key = "cmd_depth" if first_pressure != bool(i % 2) else "P"
        hold.observe({"at_ns": ns, key: 0})
    assert max(hold.max_gap_ns.values()) == 170_000_000
    assert min(hold.max_gap_ns.values()) == 133_444_815


@pytest.mark.parametrize("fault", ["missing", "pair", "late", "equal", "backwards", "both", "neither"])
def test_working_hold_refuses_gaps_or_invalid_order(fault):
    from tools.qualification.hil.dry_cadence import WorkingHoldCadence
    hold = WorkingHoldCadence()
    hold.observe(dict(at_ns=0, P=1))
    hold.observe(dict(at_ns=67_000_000, cmd_depth=0))
    row = dict(at_ns=134_000_000, P=1)
    if fault == "missing":
        row = dict(at_ns=201_000_000, cmd_depth=0)
    elif fault == "both":
        row["cmd_depth"] = 0
    elif fault == "neither":
        del row["P"]
    else:
        row["at_ns"] = {"pair": 268_000_000, "late": 170_000_001,
                        "equal": 67_000_000, "backwards": 1}[fault]
    with pytest.raises(ValueError, match="working hold status"):
        hold.observe(row)


@pytest.fixture(scope="module")
def runs(qapp, tmp_path_factory):
    folders = {}
    for profile in dry.PROFILES:
        folders[profile] = tmp_path_factory.mktemp(profile.replace("+", "_"))
        simulation.simulate_dry(profile, folders[profile])
    return folders


def events(runs, profile):
    return json.loads((runs[profile] / "dry.json").read_bytes())["events"]


@pytest.mark.parametrize("name,commands", [("D01", 4), ("D02", 25), ("D01+D02", 28), ("D03", 11)])
def test_app_rehearsal_and_replay(runs, name, commands):
    preview = dry.preview(name)
    assert preview["mode"] == "offline" and preview["commands"] == commands
    assert dry.plan(name).action is None
    with pytest.raises(ValueError):
        attended.select(name)
    report = dry_checks.replay(name, runs[name])
    assert report["status"] == ("review" if name == "D03" else "passed"), report
    assert report["command_replay"] == "passed"
    if name == "D03":
        assert report["review"] == [dry.DIRECT_EXIT_REVIEW]
    assert report["authority"] == "offline only" and report["physical_qualification"] is False
    assert report["stages"][-1]["retired"] == commands
    raw = events(runs, name)
    assert [e["kind"] for e in raw if "HELLO" in e["kind"] or "BYE" in e["kind"]] == [
        "tx_HELLO", "HELLO_ACK", "tx_GOODBYE", "BYE_ACK", "BYE_DONE"]
    assert len({e["generation"] for e in raw if e["kind"] == "status"}) == 1
    assert all(e["command"][0] not in ("DISPENSE", "CLEAR") for e in raw if e["kind"] == "tx")


def test_combined_boundary_and_immediate_controls(runs):
    profile = "D01+D02"
    report = dry_checks.replay(profile, runs[profile])
    assert [s["end_steps"] for s in report["stages"][:5]] == [
        [250, 250], [500, 250], [500, 500], [250, 250], [250, 250]]
    plateaus = [s for s in report["stages"] if "targets" in s]
    assert [s["stage"] for s in plateaus if s["hold_ms"] >= 15000] == ["working-R"]
    assert plateaus[1]["targets"] == [2512, 2075]
    for axis, working, trim in (("P", 2512, 2521), ("R", 2075, 2084)):
        i = "PR".index(axis)
        changes = [s for s in plateaus if s["stage"].endswith("-" + axis)]
        targets = [s["targets"][i] for s in changes]
        assert targets == [working, 1900, working, trim, working, 3386, 5570, 3386, working, 1638]
        assert all(abs(b - a) <= 3000 for a, b in zip(targets, targets[1:]))
        assert changes[3]["end_steps"] == changes[2]["end_steps"]  # Exact trim can be in tolerance.
    raw = events(runs, profile)
    assert [e["command"][0] for e in raw if e["kind"] == "tx"][:6] == [
        "HOME_PR_BOTH", "RESET_P", "RESET_R", "HOME_PR_BOTH", "REGULATE_PRESSURE_P", "REGULATE_PRESSURE_R"]
    assert [(e["kind"], e["seq"]) for e in raw if e["kind"] in ("tx_PAUSE", "tx_RESUME")] == [
        ("tx_PAUSE", 0), ("tx_RESUME", 0)]


def test_real_dialog_restores_width_then_exits_directly(runs):
    raw = events(runs, "D03")
    assert [e["command"] for e in raw if e["kind"] == "tx" and e["case"] in ("vacuum", "restore")] == [
        ["REFUEL_VACUUM_ENTER", 764, 20000, 5000], ["SET_WIDTH_R", 3000, 0, 0],
        ["REFUEL_VACUUM_EXIT", 2075, 0, 0]]
    dwell = dry_checks.replay("D03", runs["D03"])["stages"][3]
    assert dwell["hold_ms"] >= 60000 and dwell["samples"] > 1500
    assert dwell["pressure_range"] == {"Pressure_P": [2293, 2293], "Pressure_R": [764, 764]}


@pytest.mark.parametrize("name,stage,fault", [
    ("D01", "reset-P", "stationary"), ("D01", "reset-R", "peer"),
    ("D01+D02", "rehome", "wrong-home"), ("D01+D02", "rehome", "wrong-session"),
    ("D01+D02", "rehome", "missing-ack"), ("D01+D02", "enable", "old-reader"),
    ("D02", "rise-R", "early-retirement"), ("D02", "rise-R", "active-during-pause"),
    ("D02", "rise-R", "movement"), ("D02", "rise-R", "no-pause"),
    ("D02", "rise-R", "no-resume"), ("D02", "rise-R", "already-settled"),
    ("D02", "rise-R", "paused-fault"), ("D02", "rise-R", "pause-outside"),
    ("D02", "reverse-P", "direction"), ("D02", "reverse-R", "peer"),
    ("D02", "high-P", "old-high"), ("D01+D02", "high-R", "old-high"),
    ("D02", "high-R", "clamped"), ("D02", "trim-P", "ignored-trim"),
    ("D02", "rise-R", "missed-window"), ("D02", "working-R", "short"),
    ("D02", "high-P", "late"), ("D02", "ambient-R", "excursion"),
    ("D03", "vacuum", "short"), ("D03", "vacuum", "gap"), ("D03", "vacuum", "stale"),
    ("D03", "vacuum", "excursion"), ("D03", "vacuum", "motion"),
    ("D03", "vacuum", "inactive"), ("D03", "vacuum", "dispense"),
    ("D03", "vacuum", "saved-width"), ("D03", "restore", "wrong-target"),
    ("D03", "restore", "no-retirement"), ("D03", "restore", "normal-floor"),
    ("D03", "restore", "no-reset"), ("D03", "close", "interrupted"),
])
def test_corrupt_raw_observations_are_refused(runs, name, stage, fault):
    record = json.loads((runs[name] / "dry.json").read_bytes())
    raw = record["events"]
    rows = [e for e in raw if e["case"] == stage]
    pos = [e for e in rows if "P" in e]
    samples = [e for e in rows if "Pressure_R" in e]
    if fault in ("stationary", "wrong-home", "direction", "no-reset"):
        field, value = {"stationary": ("P", 250), "wrong-home": ("R", 500),
                        "direction": ("P", 5000), "no-reset": ("R", 18000)}[fault]
        for e in pos:
            e[field] = value
    elif fault == "peer":
        pos[1]["P"] += 100
    elif fault == "wrong-session":
        pos[2]["Regulator_motion"]["session"] += 1
    elif fault == "missing-ack":
        raw.remove(rows[1])
    elif fault == "old-reader":
        pos[0]["generation"] = "previous"
    elif fault == "old-high":
        tx, = [e for e in rows if e["kind"] == "tx"]
        assert tx["command"][1] == 5570
        tx["command"][1] = 6007
    elif fault == "ignored-trim":
        for e in samples:
            e["Tar_print"] = 2512
    elif fault == "clamped":
        for e in samples:
            e["Tar_refuel"] = e["Pressure_R"] = 5075
    elif fault == "missed-window":
        pos[0]["R"] = pos[1]["R"]
    elif fault == "early-retirement":
        for e in samples + pos:
            e["Last_completed"] = e["Last_retired"] = e["Current_command"]
    elif fault == "active-during-pause":
        next(e for e in pos if e["Transport_paused"])["print_active"] = 1
    elif fault == "movement":
        next(e for e in pos if e["Transport_paused"])["P"] += 1
    elif fault == "no-pause":
        next(e for e in pos if e["Transport_paused"])["Transport_paused"] = 0
    elif fault == "no-resume":
        raw.remove(next(e for e in rows if e["kind"] == "tx_RESUME"))
    elif fault == "already-settled":
        samples[0]["Pressure_R"] = 3386
    elif fault == "paused-fault":
        next(e for e in pos if e["Transport_paused"])["Regulator_motion"]["fault_id"] = 1
    elif fault == "pause-outside":
        pos[-1]["Transport_paused"] = 1
    elif fault in ("late", "gap"):
        for e in raw[raw.index(samples[5]):]:
            e["at_ns"] += 13_000_000_000 if fault == "late" else 100_000_000
    elif fault == "short":
        for e in raw:
            e["at_ns"] //= 2
    elif fault == "stale":
        samples[15]["Last_retired"] -= 1
    elif fault == "excursion":
        samples[3]["Pressure_R"] += 121
    elif fault == "motion":
        pos[100]["R"] -= 100
    elif fault == "inactive":
        pos[20]["print_active"] = 0
    elif fault == "dispense":
        samples[9]["drop_total"] = 1
    elif fault == "saved-width":
        samples[6]["Refuel_width"] = 100
    elif fault == "wrong-target":
        [e for e in rows if e["kind"] == "tx"][1]["command"][1] = 1638
    elif fault == "no-retirement":
        for e in pos[:7] + samples[:7]:
            e["Last_completed"] -= 1
    elif fault == "normal-floor":
        record["exit"]["samples"][2]["raw"] = 1199
    elif fault == "interrupted":
        raw.pop()
    else:
        pytest.fail(fault)
    with pytest.raises(ValueError):
        dry_checks.analyze(dry.plan(name), raw, record.get("exit"))


@pytest.mark.parametrize("profile,fault,error,last", [
    ("D01+D02", "stationary", "endpoint", "RESET_P"),
    ("D02", "pause-drift", "Paused position", "tx_PAUSE"),
    ("D03", "lost-vacuum", "hold band", "REFUEL_VACUUM_ENTER"),
])
def test_first_failure_blocks_followup_and_closes(qapp, monkeypatch, tmp_path, profile, fault, error, last):
    from tests.fakes.dry_regulators import DryBoard
    original = DryBoard.pairs

    def inject(board, count):
        if fault == "stationary" and board.seq == 2:
            board.pos[0] = 250
        if fault == "pause-drift" and board.paused:
            board.pos[0] += 5
        if fault == "lost-vacuum" and count == 25:
            board.feedback = [2293, 1638]
        return original(board, count)

    monkeypatch.setattr(DryBoard, "pairs", inject)
    with pytest.raises(ValueError, match=error):
        simulation.simulate_dry(profile, tmp_path)
    trace = json.loads((tmp_path / "incomplete.json").read_bytes())["events"]
    sent = [e["command"][0] if e["kind"] == "tx" else e["kind"] for e in trace if e["kind"].startswith("tx")]
    assert sent[-2:] == [last, "tx_GOODBYE"] and sent.count(last) == 1
    assert trace[-1]["kind"] == "BYE_DONE"
    assert dry_checks.replay(profile, tmp_path)["status"] == "failed"


@pytest.fixture
def restoration(runs):
    record = json.loads((runs["D03"] / "dry.json").read_bytes())
    rows = [e for e in record["events"] if e["case"] == "restore"]
    return rows, record["events"][0]["session"], record["exit"]


def test_d03_returns_to_ambient_inside_exit(runs, restoration):
    rows, session, proof = restoration
    report = dry_checks.replay("D03", runs["D03"])
    assert report["check_revision"] == 4 and report["simulated_exit"] == "passed"
    assert report["status"] == "review" and not report["physical_qualification"]
    assert len(report["stages"]) == 6 and dry.preview("D03")["revision"] == 3
    result = report["stages"][4]
    assert result["exit"]["reset_steps"] == 500 and result["end_steps"][1] != 500
    assert result["exit"]["settle_ticks"] == 1000
    assert result["exit"]["reset_elapsed_ms"] == 1990
    assert result["exit"]["timeout_ms"] == 4488
    assert len(proof["samples"]) == 4
    assert proof["samples"][2]["end_ms"] <= proof["motion"]["open_ms"]
    assert dry_exit.verify(rows, 9, session, proof) == result["exit"]
    # An average after the command can still be below the normal raw floor.
    first = next(e for e in rows if e.get("Last_accepted") == 9 and "Pressure_R" in e)
    assert first["Pressure_R"] < 1200 and first["Tar_refuel"] == 1638
    assert first["Last_retired"] == 8


@pytest.mark.parametrize("group,key,bad", [
    ("identity", "source", "hardware"), ("identity", "session", -1), ("identity", "reader", "other"),
    ("identity", "seq", 8), ("identity", "saved", 0), ("identity", "origin", "factory"),
    ("identity", "accepted_ns", 0), ("identity", "request_fence", 53),
    (0, "start_ms", 0), (0, "raw", 1629), (0, "id", 52), (0, "end_ms", 540),
    (1, "raw", 1647), (1, "id", 53), (1, "start_ms", 518), (1, "result", "rejected"),
    ("handoff", "busy", True), ("handoff", "consecutive_ready", False),
    ("handoff", "vent_closed", False), ("handoff", "permission", False),
    ("handoff", "ramp_complete", False), ("handoff", "switch_ms", 561),
    ("handoff", "switch_ms", 12000), ("handoff", "latest_id", 55),
    (2, "mode", "vacuum"), (2, "start_ms", 539), (2, "id", 56), (2, "raw", 1889),
    (2, "result", "invalid"), (3, "raw", 7001), (3, "start_ms", 2560), (3, "id", 256),
    ("identity", "source", "synthetic-d03-exit-v1"), ("motion", "open_ms", 545),
    ("motion", "arm_ms", 540), ("motion", "authorized", False), ("motion", "vent_open", False),
    ("motion", "terminal_ms", 550), ("motion", "reason", "stalled"), ("motion", "monitored", False),
    ("motion", "timeout_ms", 4489), ("motion", "rate_hz", 1000),
    ("motion", "requested", 0), ("motion", "emitted", 19499), ("motion", "target", 501),
    ("motion", "end", 499), ("motion", "live", 501), ("motion", "idle", False),
    ("motion", "limit", True), ("motion", "close_ms", 2549), ("motion", "output_closed", False),
    ("motion", "close_command", False), ("motion", "close_fence", 356),
    ("motion", "slices", 49), ("motion", "settle_ticks", 999), ("motion", "settle_uninterrupted", False),
    ("outcome", "decision_ms", 2561), ("outcome", "latest_id", 357), ("outcome", "published", 1638),
    ("outcome", "retirements", True), ("outcome", "retirements", 2), ("outcome", "busy", True),
    ("outcome", "permission", False), ("outcome", "continuity_break", True),
    ("outcome", "reject_delta", 1), ("outcome", "stop", "pause"), ("outcome", "fault", 42),
    ("outcome", "fresh_home", True),
])
def test_exit_requires_one_consistent_record(restoration, group, key, bad):
    rows, session, proof = restoration
    part = proof["samples"][group] if isinstance(group, int) else proof[group]
    part[key] = bad
    with pytest.raises(ValueError):
        dry_exit.verify(rows, 9, session, proof)


@pytest.mark.parametrize("elapsed", [4487, 4488, 4490])
def test_reset_completion_must_precede_deadline(restoration, elapsed):
    _, session, proof = restoration
    motion = proof["motion"]
    # Shift the remaining virtual clock and all R start counters together.
    delta = elapsed - (motion["terminal_ms"] - motion["arm_ms"])
    for key in ("terminal_ms", "close_ms"):
        motion[key] += delta
    motion["close_fence"] += delta // 10
    post = proof["samples"][-1]
    post["id"] += delta // 10
    post["start_ms"] += delta
    post["end_ms"] += delta
    proof["outcome"].update(latest_id=post["id"], decision_ms=post["end_ms"])
    identity = proof["identity"]
    args = (proof, session, 9, identity["accepted_ns"], identity["reader"])
    if elapsed < 4488:
        assert dry_exit._terminal(*args)["reset_elapsed_ms"] == elapsed
    else:
        with pytest.raises(ValueError, match="late terminal"):
            dry_exit._terminal(*args)


def test_exit_id_wrap_and_first_normal_step_boundary(restoration):
    rows, session, proof = restoration
    for record, key in [(proof["identity"], "request_fence"), (proof["handoff"], "latest_id"),
                        (proof["motion"], "close_fence"), (proof["outcome"], "latest_id"),
                        *((s, "id") for s in proof["samples"])]:
        record[key] = (record[key] - 55) & 0xffffffff
    proof["samples"][2]["raw"] = 1888
    result = dry_exit.verify(rows, 9, session, proof)
    assert result["sample_ids"][:3] == [0xfffffffe, 0xffffffff, 0]
    proof["samples"][2]["raw"] += 1
    with pytest.raises(ValueError, match="first ordinary"):
        dry_exit.verify(rows, 9, session, proof)


@pytest.mark.parametrize("field,bad", [
    ("Last_completed", 9), ("Last_retired", 9), ("Current_command", 8), ("Last_accepted", 8),
    ("Tar_refuel", 2075), ("Tar_print", 2512), ("Pressure_P", 2340), ("Refuel_width", 5000),
    ("cmd_depth", 1), ("print_active", 0), ("refuel_active", 0), ("P", 5000),
])
def test_exit_cannot_retire_or_restore_early(restoration, field, bad):
    rows, session, proof = restoration
    first = next(r for r in rows if r.get("Last_accepted") == 9 and field in r)
    first[field] = bad
    with pytest.raises(ValueError):
        dry_exit.verify(rows, 9, session, proof)


def test_normal_average_can_lag_the_switch_but_cannot_remain_in_vacuum(restoration):
    rows, session, proof = restoration
    ack = proof["identity"]["accepted_ns"]
    pressure = {int((e["at_ns"] - ack) // 10**6): e for e in rows if "Pressure_R" in e}
    pressure[540]["Pressure_R"] = 1500
    dry_exit.verify(rows, 9, session, proof)
    pressure[660]["Pressure_R"] = 1190
    with pytest.raises(ValueError, match="Impossible average"):
        dry_exit.verify(rows, 9, session, proof)


def test_d03_replay_refuses_older_or_incomplete_proof(runs, tmp_path):
    record = json.loads((runs["D03"] / "dry.json").read_bytes())
    proof = record.pop("exit")
    (tmp_path / "report.json").write_text('{"status":"passed"}')
    for bad in (record, dict(record, exit=None), dict(record, exit=[proof, proof]),
                dict(record, exit=dict(proof, samples=proof["samples"][:-1])),
                dict(record, exit=dict(proof, samples=proof["samples"][::-1])),
                dict(record, exit=proof, plan_sha256="0"*64)):
        (tmp_path / "dry.json").write_text(json.dumps(bad))
        assert dry_checks.replay("D03", tmp_path)["status"] == "failed"


@pytest.mark.parametrize("at,cause", [
    (100, "pause"), (540, "clear"), (550, "goodbye"), (555, "pause"), (560, "clear"),
    (1000, "pause"),
    (1900, "fault"), (2560, "session"), (3000, "abort"), (3560, "clear"),
])
def test_d03_interruption_withholds_exit_and_cancels_tail(qapp, monkeypatch, tmp_path, at, cause):
    from tests.fakes import dry_exit as peer
    respond = peer.exit_reply
    monkeypatch.setattr(peer, "exit_reply", lambda board, target: respond(board, target, stop=(at, cause)))
    with pytest.raises(ValueError, match="EXIT withheld " + cause):
        simulation.simulate_dry("D03", tmp_path)
    record = json.loads((tmp_path / "incomplete.json").read_bytes())
    outcome, motion = record["exit"]["outcome"], record["exit"]["motion"]
    assert outcome["stop"] == cause and outcome["stop_ms"] == at
    assert outcome["retirements"] == 0 and outcome["published"] is None
    assert outcome["fresh_home"] == (at > peer.ARM)
    assert ("open_ms" in motion) == (at > peer.OPEN)
    assert ("arm_ms" in motion) == (at > peer.ARM)
    assert ("close_ms" in motion) == (at > peer.CLOSE or (cause == "pause" and at > peer.ARM))
    sent = [e["seq"] for e in record["events"] if e["kind"] == "tx"]
    assert sent == list(range(1, 10))  # No retry or subsequent disable commands.
    assert all(e.get("Last_retired", 0) < 9 and e.get("Last_completed", 0) < 9 for e in record["events"])
    assert [e["kind"] for e in record["events"] if "BYE" in e["kind"]] == ["tx_GOODBYE", "BYE_ACK", "BYE_DONE"]
    assert not (tmp_path / "dry.json").exists()
    assert dry_checks.replay("D03", tmp_path)["status"] == "failed"


@pytest.mark.parametrize("name,expected", [("D01", "passed"), ("D03", "review")])
def test_replay_has_no_qt_or_serial_and_ignores_verdict(runs, name, expected):
    folder = runs[name]
    before = (folder / "dry.json").read_bytes()
    (folder / "report.json").write_text('{"status":"failed"}')
    script = """
import sys
from pathlib import Path
from tools.qualification.hil.dry_checks import replay
assert replay(sys.argv[2], Path(sys.argv[1]))['status'] == sys.argv[3]
assert not {'PySide6', 'serial', 'Machine_FreeRTOS', 'Controller'}.intersection(sys.modules)
"""
    subprocess.run([sys.executable, "-B", "-c", script, str(folder), name, expected], check=True, timeout=20)
    assert (folder / "dry.json").read_bytes() == before
    assert dry_checks.replay("D02", folder)["status"] == "failed"


def test_wrong_origin_and_invalid_input_fail_closed(runs, tmp_path):
    record = json.loads((runs["D01"] / "dry.json").read_bytes())
    path = tmp_path / "dry.json"
    for data in (b'{"source":1,"source":2}', b'null', b'[]', b'{"events":[]}',
                 json.dumps(dict(record, source="attended")).encode(),
                 json.dumps(dict(record, plan_sha256="0" * 64)).encode()):
        path.write_bytes(data)
        assert dry_checks.replay("D01", tmp_path)["status"] == "failed"
    with pytest.raises(ValueError):
        dry.preview("D01+D02+D03")
