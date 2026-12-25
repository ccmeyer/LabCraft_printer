"""HIL-3 offline contract. Only simulator fixtures may construct an app controller."""

from dataclasses import FrozenInstanceError, replace
import hashlib
import json
import os
import subprocess
import sys

import pytest

from tools.qualification import app_pressure_report as reference
from tools.qualification.hil import cases
from tools.qualification.hil.evidence import replay
from tools.qualification.hil.plans import Builder
from tools.qualification.hil.replay import observations
from tools.pressure_performance_log import verify
from tools.qualification.hil.simulation import simulate


@pytest.fixture(scope="module")
def captures(qapp, tmp_path_factory):
    dirs = {}
    for case in cases.CASES.values():
        dirs[case.name] = tmp_path_factory.mktemp(case.name)
        simulate(case, dirs[case.name])
    return dirs


@pytest.fixture
def sustained(captures, tmp_path):
    for name in ("simulation.json", "pressure-performance.log"):
        (tmp_path / name).write_bytes((captures["sustained"] / name).read_bytes())
    return tmp_path


@pytest.mark.parametrize("name,stages,commands", [("startup", 11, 15), ("sustained", 6, 10), ("cycle", 9, 11)])
def test_application_and_replay(captures, name, stages, commands):
    case = cases.CASES[name]
    plan = case.plan()
    assert len(plan.stages) == stages and plan.preview()["commands"] == commands
    with pytest.raises(FrozenInstanceError):
        plan.stages[0].expected.timeout = 1000
    if plan.action:
        assert tuple(s.expected for s in plan.stages) == reference.steps(plan.action)
    else:
        with pytest.raises(ValueError):
            reference.steps(name)
    folder = captures[name]
    before = (folder / "simulation.json").read_bytes()
    result = replay(case, folder)
    assert result["status"] == "passed", result.get("error", result["review"])
    assert result["source"] == "synthetic" and result["authority"] == "offline only"
    assert result["inputs"]["simulation.json"] == hashlib.sha256(before).hexdigest()
    assert len(result["observed"]["windows"]) == stages
    assert before == (folder / "simulation.json").read_bytes()
    if name == "startup":
        assert result["observed"]["perf"]["adjacent"]["min_us"] is None
    if name == "sustained":
        assert result["observed"]["windows"][-2]["progress"][0] == (75, 125)
        assert result["observed"]["perf"]["adjacent"]["count"] == 399


@pytest.mark.parametrize("name", cases.CASES)
@pytest.mark.parametrize("lost_shutdown", [False, True])
def test_interruption_cancels_remaining_recipe(qapp, tmp_path, monkeypatch, name, lost_shutdown):
    """Every pressure recipe must handle a fault at the first powered stage."""
    from tests.fakes import pressure_board as peer

    case = cases.CASES[name]
    stages = case.plan().stages
    stop = next((i for i, stage in enumerate(stages) if stage.operation == "enable_regulation"), 0)
    expected = [peer.mcu.CMD_MAP[key] for stage in stages[:stop + 1] for key, *_ in stage.expected.commands]
    board = peer.PressureBoard()
    status = board.status

    def unexpected_pause(half):
        if len(board.sent) == len(expected) + 1:
            board.paused = True
        return status(half)

    monkeypatch.setattr(board, "status", unexpected_pause)
    monkeypatch.setattr(peer, "PressureBoard", lambda: board)
    if lost_shutdown:
        write = board.write
        attempts = []

        def fail_close(frame):
            if frame[2] == peer.mcu.GOODBYE:
                attempts.append(frame[2])
                raise OSError("Lost shutdown write")
            return write(frame)

        monkeypatch.setattr(board, "write", fail_close)
        with pytest.raises(OSError, match="Lost shutdown write"):
            simulate(case, tmp_path)
        assert board.sent == [peer.mcu.HELLO, *expected] and attempts == [peer.mcu.GOODBYE]
        assert not board.is_open
        result = replay(case, tmp_path)
        assert result["status"] == "failed" and "Unhealthy transport" in result["error"]
        assert result["diagnostic"] == dict(operation=stages[stop].expected.name, primary_failure=result["error"],
                                            cleanup="failed", cleanup_failure="Lost shutdown write")
        return
    with pytest.raises(ValueError, match="Unhealthy transport") as failure:
        simulate(case, tmp_path)
    assert board.sent == [peer.mcu.HELLO, *expected, peer.mcu.GOODBYE] and not board.is_open
    path = tmp_path / "incomplete.json"
    original = path.read_bytes()
    result = replay(case, tmp_path)
    assert result["status"] == "failed" and result["authority"] == "offline only"
    assert result["diagnostic"] == dict(operation=stages[stop].expected.name, primary_failure=str(failure.value),
                                        cleanup="shutdown_acknowledged")
    assert result["inputs"][path.name] == hashlib.sha256(original).hexdigest()
    assert path.read_bytes() == original and not (tmp_path / "simulation.json").exists()
    for fault in ("missing", "mismatch", "extra"):
        saved = json.loads(original)
        events = saved["events"]
        done = next(e for e in events if e["kind"] == "BYE_DONE")
        if fault == "missing":
            events.remove(done)
        elif fault == "mismatch":
            done["seq"] += 1
        else:
            events.append(dict(events[0]))
        path.write_text(json.dumps(saved))
        changed = replay(case, tmp_path)
        assert changed["status"] == "failed" and changed["diagnostic"]["cleanup"] == "unverified"
        assert changed["diagnostic"]["primary_failure"] == str(failure.value)
    path.write_bytes(original)
    (tmp_path / "simulation.json").write_bytes(original)
    assert "Mixed incomplete" in replay(case, tmp_path)["error"]


def test_revoked_stage_and_shutdown_keep_both_failures(qapp, tmp_path, monkeypatch):
    from types import SimpleNamespace
    from tests.fakes import pressure_board as peer
    from tools.qualification.hil import attended
    from tools.qualification.hil.simulation import run_peer

    case = cases.CASES["startup"]
    board = peer.PressureBoard()
    monkeypatch.setattr(peer, "PressureBoard", lambda: board)
    binding = dict(action=case.action, suite=reference.SUITE, hil=attended.select(case.action).identity())
    denied = []

    def check():
        if board.sent:
            denied.append(len(board.sent))
            raise PermissionError("Lost permit")

    def write(send):
        check()
        return send()

    permit = SimpleNamespace(binding=binding, check=check, write=write)
    with pytest.raises(PermissionError, match="Lost permit"):
        run_peer(case.plan(), tmp_path, permit=permit)
    assert board.sent == [peer.mcu.HELLO] and denied == [1, 1] and not board.is_open
    result = replay(case, tmp_path)
    assert result["status"] == "failed"
    assert result["diagnostic"] == dict(operation="initial", primary_failure="Lost permit",
                                        cleanup="failed", cleanup_failure="Lost permit")


def test_failed_simulation_cli_keeps_primary_failure(qapp, tmp_path, monkeypatch, capsys):
    from tests.fakes import pressure_board as peer
    from tools.qualification.hil import __main__ as cli

    board = peer.PressureBoard(fault="drift")
    monkeypatch.setattr(peer, "PressureBoard", lambda: board)
    monkeypatch.setattr(cli.tempfile, "mkdtemp", lambda **kw: str(tmp_path))
    monkeypatch.setattr(sys, "argv", ["hil", "simulate", "startup"])
    capsys.readouterr()
    assert cli.main() == 1
    result = json.loads(capsys.readouterr().out)
    saved = json.loads((tmp_path / "report.json").read_bytes())
    assert saved["diagnostic"] == result["diagnostic"] == replay(cases.CASES["startup"], tmp_path)["diagnostic"]
    assert saved["status"] == "failed" and saved["error"] == saved["diagnostic"]["primary_failure"]


def test_invalid_plans_never_reach_execution():
    with pytest.raises(ValueError, match="Home"):
        Builder().enable_regulation()
    b = Builder()
    b.home_regulators()
    for bad in (True, -1, 1.1, float("nan"), "1.0"):
        with pytest.raises(ValueError):
            b.set_pressure(print_psi=bad)
    with pytest.raises(ValueError):
        b.dispense(pairs=200, rate_hz=20, timeout_s=30)
    with pytest.raises(ValueError, match="disabled"):
        b.freeze("unclosed", "test", None)
    with pytest.raises(ValueError, match="independent"):
        replace(cases.CASES["startup"], recipe=cases.sustained).plan()
    b.enable_regulation()
    with pytest.raises(ValueError, match="64 stages"):
        for _ in range(65):
            b.set_pressure(print_psi=1.0)


def test_independent_new_assertion_on_identical_frames(sustained):
    case = cases.CASES["sustained"]
    before = replay(case, sustained)

    def stricter(run):
        with pytest.raises(FrozenInstanceError):
            run.perf.adjacent.min_us = 0
        assert run.perf.adjacent.min_us >= 26000, "analysis threshold 26000 us"

    after = replay(replace(case, check=stricter, check_revision=2), sustained)
    assert after["check_revision"] == 2
    assert after["inputs"] == before["inputs"] and after["reference"] == "passed"
    assert after["status"] == "failed" and "26000" in after["error"]
    assert replay(replace(case, revision=2), sustained)["status"] == "failed"
    assert replay(replace(case, check=None), sustained)["status"] == "failed"
    assert replay(replace(case, check=lambda run: False), sustained)["status"] == "failed"


@pytest.mark.parametrize("fault,reason", [
    ("counts", "75/0"), ("bool", "incomplete"), ("missing", "unconfirmed"),
    ("hole", "receive index"), ("session", "wrong session"), ("stale", "generation"),
    ("acks", "acknowledgment"), ("target", "unconfirmed"), ("deadline", "late"),
    ("stall", "stalled"), ("close", "handshake"), ("generation", "missing reader"),
])
def test_negative_replay(sustained, fault, reason):
    path = sustained / "simulation.json"
    record = json.loads(path.read_bytes())
    events = record["events"]
    home = [e for e in events if e["case"] == "home" and e["kind"] == "status"]
    if fault in ("counts", "bool"):
        next(e for e in events if e.get("drop_total") == 75)["drop_remain"] = 0 if fault == "counts" else False
    elif fault == "missing":
        events[:] = [e for e in events if not (e["case"] == "home" and "R" in e)]
    elif fault == "hole":
        events.remove(home[0])
    elif fault == "session":
        home[0]["Regulator_motion"]["session"] += 1
    elif fault == "stale":
        home[0]["generation"] = "other"
    elif fault == "generation":
        for e in events:
            if e["kind"] == "status":
                e["generation"] = ""
    elif fault == "acks":
        a, b = [e for e in events if e["kind"] == "accepted" and e["case"] == "widths"]
        a["seq"], b["seq"] = b["seq"], a["seq"]
    elif fault == "target":
        for e in home:
            if "Tar_print" in e:
                e["Tar_print"] += 1
    elif fault in ("deadline", "stall"):
        for e in events[events.index(home[1]):]:
            e["at_ns"] += (37 if fault == "deadline" else 3) * 10**9
    elif fault == "close":
        events.pop()
    path.write_text(json.dumps(record))
    result = replay(cases.CASES["sustained"], sustained)
    assert result["status"] == "failed" and reason in result["error"].lower(), result.get("error")
    if fault == "counts":
        assert result["reference"] == "passed"  # Deliberate HIL-3 difference.


@pytest.mark.parametrize("old,new,status", [
    ("25000,25000,25000", "25000,25000,75001", "review"),
    ("25000,25000,25000", "24999,25000,25000", "failed"),
    ("phase n=399", "phase n=398", "failed"),
    ("generation=2", "generation=1", "failed"),
    ("CLOSED", "", "failed"),
])
def test_recorder_checks_are_mandatory(sustained, old, new, status):
    log = sustained / "pressure-performance.log"
    log.write_bytes(log.read_bytes().replace(old.encode(), new.encode()))
    path = sustained / "simulation.json"
    saved = json.loads(path.read_bytes())
    saved["log_sha256"] = hashlib.sha256(log.read_bytes()).hexdigest()
    path.write_text(json.dumps(saved))
    result = replay(cases.CASES["sustained"], sustained)
    assert result["status"] == status
    if status == "review":
        assert "75001" in result["review"][0]
    if new.startswith("24999"):
        assert "399 intervals" in result["error"] and "24999 us" in result["error"]


def test_cli_replay_does_not_load_application_or_allow_optimized_checks(sustained):
    script = ("from tools.qualification.hil.__main__ import main\n"
              "import sys\ncode = main()\n"
              "if {'serial', 'Machine_FreeRTOS', 'PySide6'} & sys.modules.keys(): raise RuntimeError('hardware import')\n"
              "raise SystemExit(code)")
    for options, expected in (([], 0), (["-O"], 1)):
        process = subprocess.run([sys.executable, "-B", *options, "-c", script, "replay", "sustained", str(sustained)],
                                 env={k: v for k, v in os.environ.items() if k != "PYTHONOPTIMIZE"},
                                 capture_output=True, text=True, timeout=30)
        assert process.returncode == expected, process.stderr
        result = json.loads(process.stdout)
        if options:
            assert "assertions disabled" in result["error"]


def test_host_review_threshold_is_for_matched_bench_data(sustained):
    case = cases.CASES["sustained"]
    saved = json.loads((sustained / "simulation.json").read_bytes())
    events = saved["events"]
    ack = next(i for i, e in enumerate(events) if e["kind"] == "accepted")
    for row in events[ack:]:
        row["at_ns"] += 11_000_000
    checks = reference.analyze(events, case.action)
    session = verify(sustained / "pressure-performance.log", saved["ids"], app_pairs=200)["sessions"][1]
    args = case.plan(), events, checks, session
    _, peaks, review = observations(*args, synthetic=False)
    assert any("host_ack" in reason for reason in review)
    _, simulated, review = observations(*args, synthetic=True)
    assert simulated == peaks and peaks["host_ack"] > 10000 and not review
