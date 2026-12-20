"""Numbered Pressure logger v2. No port, Pi or device authorization."""

import hashlib
import json

import pytest

from test_pressure_cadence_report import report
from tests.fakes.pressure_log import peak_fixture, perf_data, session
from tools import pressure_performance_log as log
from tools.qualification.hil import cases
from tools.qualification.hil.evidence import replay
from tools.qualification.hil.peaks import compare_trace, short_reference
from tools.qualification.hil.simulation import simulate


IDS = [11, 23, 12]


def read(tmp_path, raw):
    path = tmp_path / "log.txt"
    path.write_bytes(raw.encode())
    return log.verify(path, IDS, app_pairs=200, recorder_version=2)["sessions"]


def test_overlapping_maxima_across_rollover(tmp_path):
    raw, trace = peak_fixture(IDS)
    before, train, after = read(tmp_path, raw)
    assert before["peak_windows"] == after["peak_windows"] == {}
    compare_trace(train, trace)
    windows = train["peak_windows"]
    assert [(p["maximum_us"], p["over"]) for p in windows.values()] == [
        (94981, 1), (121000, 1), (125000, 1)]
    assert [[p["ordinal"] for p in window["ending_pulses"]] for window in windows.values()] == [
        [201], [200, 201], [201, 202]]
    assert windows["adjacent"]["ending_pulses"][0]["reg_ms"] == 60
    assert train["update_max_us"] == 1
    # No existing approved v1 workflow silently consumes new diagnostics.
    with pytest.raises(ValueError):
        log.verify(tmp_path / "log.txt", IDS, app_pairs=200)
    with pytest.raises(ValueError):
        read(tmp_path, perf_data(IDS, 200))


@pytest.mark.parametrize("old,new", [
    ("begin v=2", "begin v=1"), ("flags=0", "flags=32"), ("[Perf] 43 ", "[Perf] 44 "),
    ("peak 1 id=23", "peak 1 id=24"), ("peak 4 id=23 generation=2", "peak 4 id=23 generation=1"),
    ("peak 4 ", "peak 3 "), ("pairs=200", "pairs=10"), ("done=400", "done=399"),
    ("pairs=0 done=0 over=0", "pairs=0 done=0 over=1"), ("over=1,1,1", "over=0,1,1"),
    ("over=1,1,1", "over=1,2,1"), ("0,0,0,0,398,1", "0,1,0,0,397,1"),
    ("over=1,1,1", "over=2,1,1"), ("over=1,1,1", "over=1,1,200"),
    ("pulse=200 ", "pulse=198 "), ("pulse=202 ", "pulse=201 "), ("pulse=201 ", "pulse=401 "),
    ("start_us=4294943314", "start_us=4294943315"), ("start_us=101018", "start_us=4294967296"),
    ("gap_us=94981", "gap_us=94982"), ("ms=60,0,0,0", "ms=59,0,0,0"),
    ("ms=0,0,0,2", "ms=0,1,0,2"), ("ms=0,0,0,2", "ms=0,0,0,65536"),
    ("age=3 mask=3", "age=21 mask=3"), ("age=3 mask=3", "age=3 mask=2"),
    ("age=3 mask=3", "age=3 mask=17"), ("50382,121000", "50382,121001"),
    ("admission n=400", "admission n=399"), ("updates n=200", "updates n=0"),
    ("end id=23", "end id=12"), ("CLOSED", ""),
])
def test_unusable_evidence(tmp_path, old, new):
    raw, _ = peak_fixture(IDS)
    assert old in raw
    with pytest.raises(ValueError):
        read(tmp_path, raw.replace(old, new, 1))


def test_complete_short_train_matches_original_cadence_trace(tmp_path, report):
    def part(run, gen, extra=()):
        train = gen == 3
        tasks = log.TASKS | log.HOME_TASKS if train else log.TASKS
        split = 3 if train else 0
        raw = session(run, gen, tasks, extra[:split], peaks=extra[split:]).replace("begin v=1", "begin v=2")
        if not train:
            for metric in ("phase", "pulseP", "pulseR"):
                raw = raw.replace(f"{metric} n=1 us=3,3,3 bins=1,0,0,0,0,0",
                                  f"{metric} n=0 us=0,0,0 bins=0,0,0,0,0,0")
        if train:
            raw = raw.replace("starts=0", "starts=10").replace("admission n=0", "admission n=20")
            for metric, count, span in (("phase", 19, 25000), ("pulseP", 9, 50000), ("pulseR", 9, 50000)):
                raw = raw.replace(f"{metric} n=1 us=3,3,3 bins=1,0,0,0,0,0",
                                  f"{metric} n={count} us={span},{span},{span} bins=0,0,0,0,{count},0")
        return raw

    idle = ["peaks pairs=0 done=0 over=0,0,0"]
    extra = [f"export {i} ms=30 n=1,1 gap_us=3,3 rejects=0,0 valid=1 loop_ms=6 select=0 read=0 recover=0 hal=0"
             for i in range(3)]
    extra += ["peaks pairs=10 done=20 over=0,0,0"]
    for i, n in enumerate((2, 2, 3, 3, 4)):
        extra.append(f"peak {i} id=23 generation=3 pulse={n} start_us={25000*(n-1)-12000} "
                     "gap_us=25000 ms=12,0,0,2 age=5 mask=3")
    path = tmp_path / "cadence.log"
    raw = "CP2102 /dev/ttyUSB0 55\nREADY\n" + part(11, 1, idle) + part(12, 2, idle) + part(23, 3, extra)
    path.write_bytes((raw + "CLOSED\n").encode())
    result = log.verify(path, [11, 12, 23], open_air=True, export_points=True, recorder_version=2)
    assert result["sessions"][2]["peak_windows"] == short_reference(report)


def test_synthetic_replay_costs_and_trace_binding(tmp_path, qapp):
    case = cases.CASES["sustained"]
    with pytest.raises(ValueError):
        simulate(cases.CASES["startup"], tmp_path, peaks=True)
    simulate(case, tmp_path, peaks=True)
    result = replay(case, tmp_path)
    assert result["status"] == "review" and len(result["review"]) == 3
    assert result["trace_comparison"] == "matched synthetic pulses"
    assert result["peak_windows"]["print"]["maximum_us"] == 121000
    path = tmp_path / "simulation.json"
    saved = json.loads(path.read_bytes())
    data = tmp_path / "pressure-performance.log"
    raw = data.read_bytes().replace(b"0.125,1", b"0.125,6").replace(b"scan_us=210", b"scan_us=5001")
    raw = raw.replace(b"admission n=400 us=0,0,0", b"admission n=400 us=0,0,26")
    data.write_bytes(raw)
    saved["log_sha256"] = hashlib.sha256(raw).hexdigest()
    path.write_text(json.dumps(saved))
    reviewed = replay(case, tmp_path)
    assert reviewed["status"] == "review" and len(reviewed["review"]) == 6
    pulses = tmp_path / "pulses.json"
    trace = json.loads(pulses.read_bytes())
    trace["pulses"][200]["reg_ms"] -= 1
    pulses.write_text(json.dumps(trace))
    assert "Unbound" in replay(case, tmp_path)["error"]
    saved["pulses_sha256"] = hashlib.sha256(pulses.read_bytes()).hexdigest()
    path.write_text(json.dumps(saved))
    assert "differ" in replay(case, tmp_path)["error"]


def test_trace_cannot_mix_generations_or_hide_an_unfinished_timer(tmp_path):
    raw, trace = peak_fixture(IDS)
    train = read(tmp_path, raw)[1]
    for change in (dict(run_id=24), dict(generation=3), dict(run_id=True)):
        with pytest.raises(ValueError):
            compare_trace(train, dict(trace, **change))
    trace["pulses"][2]["done"] = 0
    with pytest.raises(ValueError):
        compare_trace(train, trace)
