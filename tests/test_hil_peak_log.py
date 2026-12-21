"""Numbered Pressure logger v2. No port, Pi or device authorization."""

import hashlib
import json

import pytest

from test_pressure_cadence_report import report
from tests.fakes.pressure_log import diagnostic_log, peak_fixture, perf_data
from tools import pressure_performance_log as log
from tools.qualification.hil import cases
from tools.qualification.hil.evidence import replay
from tools.qualification.hil.peaks import compare_trace, screen_campaign, short_reference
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
    ("port=1 rejects=0", "port=1 rejects=1"), ("sent=1,1", "sent=2,1"),
    ("freshR n=1 us=3,3,3 bins=1,", "freshR n=0 us=0,0,0 bins=0,"),
    ("statusTx n=2 us=3,3,3 bins=2,", "statusTx n=1 us=3,3,3 bins=1,"),
    ("end id=23", "end id=12"), ("CLOSED", ""),
])
def test_unusable_evidence(tmp_path, old, new):
    raw, _ = peak_fixture(IDS)
    assert old in raw
    with pytest.raises(ValueError):
        read(tmp_path, raw.replace(old, new, 1))


def test_complete_short_train_matches_original_cadence_trace(tmp_path, report):
    path = tmp_path / "cadence.log"
    path.write_bytes(diagnostic_log([11, 12, 23]).encode())
    result = log.verify(path, [11, 12, 23], open_air=True, export_points=True, recorder_version=2)
    assert result["sessions"][2]["peak_windows"] == short_reference(report)


def test_short_series_checks_later_trains_and_exact_free_stack(tmp_path, report):
    ids = [11, 12, 23, 24, 25]
    path = tmp_path / "series.log"
    path.write_bytes(diagnostic_log(ids).encode())
    sessions = log.verify(path, ids, open_air=True, export_points=True, recorder_version=2)["sessions"]
    trials = [report, dict(report, run_id=25)]
    assert screen_campaign(sessions, trials)["matched_trains"] == 2
    with pytest.raises(ValueError, match="reference session"):
        screen_campaign(sessions, trials[::-1])
    with pytest.raises(ValueError, match="Incomplete"):
        screen_campaign(sessions, trials[:1])
    sessions[4]["peak_windows"]["print"]["over"] = 1
    with pytest.raises(ValueError, match="full trace"):
        screen_campaign(sessions, trials)
    sessions[4]["peak_windows"]["print"]["over"] = 0
    sessions[0].update(minimum_heap_bytes=12000, scan_us=5000, update_max_us=5, critical_max_us={"sample": 25})
    sessions[0]["stack_words"]["PRNT"] = 96
    assert not screen_campaign(sessions, trials)["review"]
    sessions[0]["stack_words"]["PRNT"] = 95
    sessions[4].update(minimum_heap_bytes=11999, scan_us=5001, update_max_us=6, critical_max_us={"sample": 26})
    assert len(screen_campaign(sessions, trials)["review"]) == 5
    sessions[0]["stack_words"]["PRNT"] = 385
    with pytest.raises(ValueError, match="impossible free stack"):
        screen_campaign(sessions, trials)


@pytest.mark.parametrize("version", [2, 3])
def test_synthetic_replay_costs_and_trace_binding(tmp_path, qapp, version):
    case = cases.CASES["sustained"]
    with pytest.raises(ValueError):
        simulate(cases.CASES["startup"], tmp_path, peaks=True)
    simulate(case, tmp_path, peaks=True)
    if version == 3:
        path = tmp_path / "simulation.json"
        data = tmp_path / "pressure-performance.log"
        raw = data.read_bytes().replace(b"begin v=2 ", b"begin v=3 ")
        data.write_bytes(raw)
        saved = json.loads(path.read_bytes())
        saved.update(recorder_version=3, log_sha256=hashlib.sha256(raw).hexdigest())
        path.write_text(json.dumps(saved))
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


@pytest.mark.parametrize("name,starts", [("startup", 0), ("sustained", 200)])
def test_standalone_v4_app_is_offline_and_bound(tmp_path, qapp, name, starts):
    from tools import hil_pilot_contract as contract
    from tests.fakes.pressure_shutdown import app_windows

    case = cases.CASES[name]
    image, stamp = contract.SHUTDOWN_REVIEW_BUILD
    with pytest.raises(ValueError, match="reviewed recorder"):
        contract.app_pressure_preview(case.action, image)
    assert contract.peak_recorder(image) is None
    assert not contract.pressure_profile(case.action, image)["cp2102_capture"]
    simulate(case, tmp_path, pressure_v4=True)
    result = replay(case, tmp_path)
    assert result["status"] == result["reference"] == "passed", result.get("error")
    assert result["source"] == "synthetic" and result["authority"] == "offline only"
    assert (result["image"], result["build_stamp"]) == (image, stamp)
    assert result["observed"]["perf"]["starts"] == (starts, starts)
    assert [s["visits"] for s in result["recorder"]["generations"]] == [12, 12, 12]
    assert result["recorder"]["drain_s"] is None
    path = tmp_path / "simulation.json"
    saved = json.loads(path.read_bytes())
    for change in (dict(image=contract.SHUTDOWN_PREVIEW_IMAGE), dict(build_stamp="other"),
                   dict(ids=saved["ids"][::-1]), dict(recorder_version=3)):
        path.write_text(json.dumps(dict(saved, **change)))
        assert replay(case, tmp_path)["status"] == "failed"

    data = tmp_path / "pressure-performance.log"
    raw = data.read_bytes()

    def substitute(other):
        data.write_bytes(other)
        path.write_text(json.dumps(dict(saved, log_sha256=hashlib.sha256(other).hexdigest())))
        return replay(case, tmp_path)

    wrong, _ = peak_fixture(saved["ids"], startup=not starts, sent=(1, 1), nominal=True)
    assert "status totals" in substitute(app_windows(wrong.encode()))["error"]
    assert substitute(raw.replace(b"slot=5 ", b"slot=4 ", 1))["status"] == "failed"
    assert substitute(raw.removesuffix(b"CLOSED\n"))["status"] == "failed"
    reviewed = substitute(raw.replace(b"scan_us=210", b"scan_us=5001", 1))
    assert reviewed["status"] == "review" and "Generation 1" in str(reviewed["review"])
    assert substitute(raw)["status"] == "passed"
    pulses = tmp_path / "pulses.json"
    if starts:
        assert result["trace_comparison"] == "matched synthetic pulses"
        trace = json.loads(pulses.read_bytes())
        assert len(trace["pulses"]) == 400
        decoded = log.verify_app(raw, saved["ids"], case.action, recorder_version=4,
                                 recorder_build=(image, stamp))
        session = decoded["sessions"][1]
        session["shutdown"]["ports"][0]["open_us"] = trace["pulses"][-1]["start_us"]
        with pytest.raises(ValueError, match="pre-shutdown"):
            compare_trace(session, trace)
        trace["pulses"][-1]["done"] = 0
        pulses.write_text(json.dumps(trace))
        path.write_text(json.dumps(dict(saved, pulses_sha256=hashlib.sha256(pulses.read_bytes()).hexdigest())))
        assert "Unverified pulse 400" in replay(case, tmp_path)["error"]
    else:
        assert not result["peak_windows"] and not pulses.exists()
        pulses.write_text("{}")
        assert "Unexpected pulse trace" in replay(case, tmp_path)["error"]


def test_v4_simulation_rejects_mixed_or_custom_work_before_peer(tmp_path):
    with pytest.raises(ValueError):
        simulate(cases.CASES["cycle"], tmp_path, pressure_v4=True)
    with pytest.raises(ValueError):
        simulate(cases.CASES["sustained"], tmp_path, peaks=True, pressure_v4=True)
    assert not list(tmp_path.iterdir())


def test_trace_cannot_mix_generations_or_hide_an_unfinished_timer(tmp_path):
    raw, trace = peak_fixture(IDS)
    train = read(tmp_path, raw)[1]
    for change in (dict(run_id=24), dict(generation=3), dict(run_id=True)):
        with pytest.raises(ValueError):
            compare_trace(train, dict(trace, **change))
    trace["pulses"][2]["done"] = 0
    with pytest.raises(ValueError):
        compare_trace(train, trace)
