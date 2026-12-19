"""Simulated LC-001 serial evidence, without opening a device or running ssh."""
import io
import shlex
from types import SimpleNamespace

import pytest

from test_timed_safe_pilot import campaign, runner

log = runner.performance


def session(run, generation, tasks=log.TASKS, extra=()):
    identity = f"id={run} generation={generation}"
    lines = [
        f"begin v=1 {identity} ms=100 flags=0",
        f"memory heap=2200 minimum=2048 scan_us=210 tasks={len(tasks)} flash_n=0 flash_words=0",
        *[f"stack {task} words=150" for task in sorted(tasks)],
        "status attempts=1,1 sent=1,1 pending=0",
        *[f"port={port} rejects=0 starts=0 holds=0,0,0,0,0,0,0" for port in (0, 1)],
        *[f"{name} n=1 us=3,3,3 bins=1,0,0,0,0,0" for name in log.INTERVALS],
        *[f"critical {name} n=0 us=0,0,0" for name in log.SECTIONS],
        *extra,
        "updates n=200 us=0,0.125,1", f"end {identity} flags=0",
    ]
    return "".join(f"[Perf] {i} {line}\n" for i, line in enumerate(lines))


@pytest.mark.parametrize("change", [None, ("flags=0", "flags=16"), ("id=1 ", "id=2 "),
    ("generation=2", "generation=1"), ("[Perf] 2 ", "[Perf] 4 "), ("stack LED ", "stack IDLE "),
    ("words=150", "words=0"), ("bins=1,", "bins=0,"), ("end id", "bad id"), ("CLOSED", "")])
def test_summary(tmp_path, change):
    path = tmp_path / "perf.log"
    raw = "CP2102 /dev/ttyUSB1 123\nREADY\n" + session(1, 1) + session(22, 2) + "CLOSED\n"
    path.write_bytes((raw.replace(*change, 1) if change else raw).encode())
    if change:
        with pytest.raises(ValueError):
            log.verify(path, [1, 22])
    else:
        reports = log.verify(path, [1, 22])["sessions"]
        assert reports[1]["stack_words"]["PRegR"] == 150
        assert reports[0]["minimum_heap_bytes"] == 2048
        with pytest.raises(ValueError):
            log.verify(path, [1, 1])


def test_workers_only_after_first_home(tmp_path):
    path = tmp_path / "perf.log"
    raw = ("CP2102 /dev/ttyUSB1 123\nREADY\n" + session(1, 1) + session(2, 2)
           + session(3, 3, log.TASKS | log.HOME_TASKS) + "CLOSED\n")
    path.write_bytes(raw.encode())
    with pytest.raises(ValueError, match="inventory"):
        log.verify(path, [1, 2, 3])
    assert len(log.verify(path, [1, 2, 3], open_air=True)["sessions"][2]["stack_words"]) == 18


@pytest.mark.parametrize("change", [None, ("valid=1", "valid=0"), ("export 2", "export 1"),
                                    ("ms=30", "ms=19"), ("gap_us=3", "gap_us=4"), ("rejects=0,0", "rejects=1,0")])
def test_export_observations_bound_to_full_workload(tmp_path, change):
    path = tmp_path / "perf.log"
    points = [f"export {i} ms={10*(i+1)} n=1,1 gap_us=3,3 rejects=0,0 valid=1 loop_ms=6 "
              "select=0 read=0 recover=0 hal=0" for i in range(3)]
    tasks = log.TASKS | log.HOME_TASKS
    raw = ("CP2102 /dev/ttyUSB1 123\nREADY\n" + session(1, 1) + session(2, 2)
           + session(3, 3, tasks, points) + session(4, 4, tasks)
           + session(5, 5, tasks, points) + "CLOSED\n")
    path.write_bytes((raw.replace(*change, 1) if change else raw).encode())
    if change:
        with pytest.raises(ValueError):
            log.verify(path, [1, 2, 3, 4, 5], open_air=True, export_points=True)
    else:
        sessions = log.verify(path, [1, 2, 3, 4, 5], open_air=True, export_points=True)["sessions"]
        assert [s["generation"] for s in sessions if "export" in s] == [3, 5]
        assert sessions[2]["export"]["after"]["ms"] == 30
        with pytest.raises(ValueError):
            log.verify(path, [1, 2, 3, 4, 5], open_air=True)


def test_separate_debug_faults_and_exclude_unrelated_traffic():
    scope = {}
    exec(log.ROUTING, scope)
    perf, errors = io.BytesIO(), io.BytesIO()
    for line in [b"other traffic", b"[Perf] 1 memory\r", b"[Regulator] fault port=0 phase=10 reason=9\r",
                 b"[Pressure] source=control check=flat", b"[Home 3] canceled", b"[Stepper 1] wait timeout"]:
        scope["route"](line, perf, errors)
    assert perf.getvalue() == b"[Perf] 1 memory\n"
    assert errors.getvalue().splitlines() == [
        b"LC-DIAG [Regulator] fault port=0 phase=10 reason=9",
        b"LC-DIAG [Pressure] source=control check=flat", b"LC-DIAG [Home 3] canceled",
        b"LC-DIAG [Stepper 1] wait timeout"]


def test_inventory_does_not_open_serial():
    args = log.command("offline.invalid", None)
    assert args[-2] == "labcraft@offline.invalid"
    source = shlex.split(args[-1])[-1]
    assert source == log.INVENTORY and "os.open(" not in source
    compile(source + log.READER, "<debug adapter>", "exec")
    with pytest.raises(ValueError):
        log.command("bad host", None)
    with pytest.raises(ValueError):
        log.command("offline.invalid", None, seconds=3000)


@pytest.mark.parametrize("fault", [None, "busy", "interrupted", "lost", "regulator"])
def test_owned_observer_cleanup_and_postflight(campaign, monkeypatch, tmp_path, fault):
    args = campaign.args
    args.capture_performance = True
    args.production_service_candidate = campaign.pilot["remote_roundtrip"]["stages"][0]["source_commit"]
    args.attended_confirmation = runner.contract.PRODUCTION_SERVICE_CONFIRMATION
    closed = []

    def start(cmd, stdin, stdout, stderr):
        assert campaign.calls[-1] == "lock-check"
        assert "os.O_RDONLY" in cmd[-1] and "ttyAMA" not in cmd[-1] and "sudo" not in cmd[-1]
        if fault != "busy":
            stdout.write(b"CP2102 /dev/ttyUSB0 123\nREADY\n")
            stdout.flush()
        pipe = io.BytesIO()

        def finish(timeout):
            assert pipe.closed
            closed.append(True)
            if fault in ("interrupted", "regulator"):
                stderr.write(b"LC-DIAG [Regulator] fault port=1 phase=10 reason=13\n")
            if fault != "lost":
                stdout.write(b"CLOSED\n")
                stdout.flush()

        return SimpleNamespace(stdin=pipe, wait=finish, poll=lambda: 1 if fault == "busy" else None, returncode=0)

    monkeypatch.setattr(log.subprocess, "Popen", start)
    if fault == "interrupted":
        campaign.failures.add("safe-pilot")
    # This fixture deliberately has no valid service receipt.
    assert campaign.run() == 2
    assert closed == [True] and campaign.calls[-1] == "final-status"
    assert ("safe-pilot" in campaign.calls) == (fault != "busy")
    assert campaign.result()["final_released_state_sha256"] == "final"
    if fault in ("busy", "lost"):
        assert "CP2102" in campaign.result()["error"]
    if fault in ("interrupted", "regulator"):
        assert b"reason=13" in (tmp_path / args.run_id / "debug-reader.stderr").read_bytes()
        assert ("safe-pilot exited" if fault == "interrupted" else "Controller fault") in campaign.result()["error"]
