"""D01–D03 exercise the app, offline peer and replay without a printer."""

import json
import subprocess
import sys

import pytest

from tools.qualification.hil import attended, dry, dry_checks, simulation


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
        assert targets == [working, 1900, working, trim, working, 3386, 6007, 3386, working, 1638]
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
    raw = events(runs, name)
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
        samples[7]["Pressure_R"] = 764
    elif fault == "interrupted":
        raw.pop()
    else:
        pytest.fail(fault)
    with pytest.raises(ValueError):
        dry_checks.analyze(dry.plan(name), raw)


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


def test_replay_has_no_qt_or_serial_and_ignores_verdict(runs):
    folder = runs["D01"]
    before = (folder / "dry.json").read_bytes()
    (folder / "report.json").write_text('{"status":"failed"}')
    script = """
import sys
from pathlib import Path
from tools.qualification.hil.dry_checks import replay
assert replay('D01', Path(sys.argv[1]))['status'] == 'passed'
assert not {'PySide6', 'serial', 'Machine_FreeRTOS', 'Controller'}.intersection(sys.modules)
"""
    subprocess.run([sys.executable, "-B", "-c", script, str(folder)], check=True, timeout=20)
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
