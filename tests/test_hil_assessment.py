"""Offline HIL-5C. Synthetic witnesses never identify an attended qualification."""

from dataclasses import replace
import hashlib
import json
import sys

import pytest

from tools.qualification.hil import assessment
from tools.qualification.hil.comparisons import compare_valves
from tools.qualification.hil.factory import (
    Transition, check_cycle, check_motion, inspect_full, pressure_cycle_targets,
)
from tools.qualification.manifest import load_manifest
from tests.fakes.pressure_log import perf_data
from tools.qualification.hil.peaks import SAMPLE, peak_windows, short_reference
from test_hil_comparisons import valves, xy
from test_pressure_cadence_report import report


def test_audit_against_live_sources():
    audit = assessment.inventory()
    assert audit["descriptors"] == 100
    assert audit["safe"] == {"Checked": 19, "Gated": 11, "Outside": 70}
    assert audit["build"] == {"Shared": 61, "Developer only": 39}
    assert audit["active_ids"] == 91 and audit["manifests"] == {"active": 25, "archived": 29}
    assert audit["assessment"] == {"Python": 2, "Keep": 37, "Split": 56, "Reuse": 5}
    assert audit["comparison_candidates"] == [2002, 2475]


@pytest.mark.parametrize("change", ["#if UNKNOWN", "#endif", "{123u, \"x\", \"x\", \"FULL\", \"x\"},"])
def test_unknown_registry_layout_or_duplicate_fails(change):
    with pytest.raises(ValueError):
        assessment._registry('kPressureTraceCustomTestId = 2110u; kDiagnosticTests[] = {\n'
                             '{123u, "x", "x", "FULL", "x"},\n' + change + '\n};')


def test_valve_comparison_accepts_only_exact_emitter_name_or_full_name():
    raw = valves()
    for row in raw["results"]:
        row["name"] = row["name"][:32]
    assert compare_valves(raw, selector=2499, run_id=55, image_sha256="a"*64).result(2475).passed
    raw["results"][0]["name"] = raw["results"][0]["name"][:-1]
    with pytest.raises(ValueError):
        compare_valves(raw, selector=2499, run_id=55, image_sha256="a"*64)


def motion():
    return dict(test_id=2002, name="motion_absolute_move_bounds_full",
                metrics=dict(target_x=400, target_y=400, target_z=0, bound_violation=0, final_error_steps=4),
                **{"pass": True})


def test_motion_uses_actual_reference_and_both_endpoints():
    frames = xy(9, 104, 102), xy(10, 401, 398), xy(11, 108, 100)
    opts = dict(route="coordinated_xy", feed_hz=4000)
    row = motion()
    assert check_motion(row, *frames, **opts).passed
    with pytest.raises(ValueError, match="disagrees"):
        check_motion(row, *frames[:2], xy(11, 109, 100), **opts)
    row["pass"] = False
    row["metrics"].update(final_error_steps=5)
    assert not check_motion(row, *frames[:2], xy(11, 109, 100), **opts).passed


@pytest.mark.parametrize("change", [dict(X=2**32), dict(generation=123), dict(Last_retired=True),
                                   dict(Last_retired=0xffffffff), dict(rx=0), dict(Last_completed=0)])
def test_invalid_motion_reference(change):
    with pytest.raises(ValueError):
        check_motion(motion(), dict(xy(1, 100, 100), **change), xy(2, 400, 400), xy(3, 104, 100),
                     route="coordinated_xy", feed_hz=4000)


def cycle(channel="p"):
    # Independent golden sequence. Spans are measured at the six marked endpoints.
    targets = [2512, 3386] + [2512, 3386, 4259, 3386] * 3 + [2512, 1638]
    positions = {2: 1500, 6: 1200, 10: 1506, 4: 4000, 8: 4014, 12: 4090}
    steps = []
    previous = 1638
    for i, target in enumerate(targets):
        extreme = target + (9 if previous < target else -7)
        if i == 15:
            extreme -= 100  # Restore is excluded only from overshoot and endpoint spans.
        steps.append(Transition(i, target, previous, target + (4 if i == 15 else 1),
                                extreme, 120 + i, 4100, 3100, positions.get(i, 500), True))
        previous = target
    number, label = (2214, "print") if channel == "p" else (2215, "refuel")
    metrics = dict(ch=channel, settle_max_ms=135, err_max=4, low_dn_span=306, high_up_span=90,
                   over=9, under=7, home_to=0, ready_miss=0, timeout=0, guard=0, motor_abs_max=4100,
                   motor_delta_max=3100, max_jump=874, slew=1, cap_hz=16000)
    row = {"test_id": number, "name": f"pressure_target_cycle_{label}_factory"[:32],
           "pass": True, "metrics": metrics}
    return row, steps


@pytest.mark.parametrize("channel", ["p", "r"])
def test_cycle_separates_setup_return_and_restore(channel):
    row, steps = cycle(channel)
    assert list(pressure_cycle_targets(1638)) == [s.target for s in steps]
    assert check_cycle(row, steps, baseline=1638, channel=channel, home_ok=True) == row["metrics"]
    assert list(pressure_cycle_targets(3386)) == [3386] + [2512, 3386, 4259, 3386] * 3 + [3386]


@pytest.mark.parametrize("fault", ["home", "port", "abort", "missing", "duplicate", "order", "wrong_target",
                                    "absolute_guard", "delta_guard", "timeout", "fail", "span", "gate"])
def test_cycle_cannot_reconstruct_missing_or_failed_witnesses(fault):
    row, steps = cycle()
    changes = {"abort": dict(accepted=False), "wrong_target": dict(target=2513),
               "absolute_guard": dict(motor_abs_max=80000), "delta_guard": dict(motor_delta_max=50000)}
    if fault in changes:
        steps[2] = replace(steps[2], **changes[fault])
    elif fault == "missing":
        steps.pop()
    elif fault == "duplicate":
        steps[2] = steps[6]
    elif fault == "order":
        steps.reverse()
    elif fault == "fail":
        row["pass"] = False
    elif fault == "span":
        row["metrics"]["low_dn_span"] += 1
    elif fault in ("gate", "timeout"):
        row["metrics"][fault] = 1
    with pytest.raises(ValueError):
        check_cycle(row, steps, baseline=1638, channel="r" if fault == "port" else "p", home_ok=fault != "home")


def suite(pressure=True):
    manifest = load_manifest("pressure_regulator_v1" if pressure else "factory_acceptance_v3")
    focus = {2214: cycle()[0], 2215: cycle("r")[0], 2002: motion()}
    rows = [focus.get(i, {"test_id": i, "name": "fixture", "metrics": {}, "pass": True})
            for i in manifest.expected_test_ids]
    return dict(profile="FULL", run_id=77, aborted=False, results=rows,
                summary=dict(total=len(rows), passed=len(rows), failed=0))


@pytest.mark.parametrize("fault", ["abort", "inventory", "summary", "wrong_name", "wrong_run", "wrong_mode"])
def test_incomplete_reports_are_ineligible(fault):
    raw = suite()
    if fault == "abort":
        raw["aborted"] = True
    elif fault == "inventory":
        raw["results"][0]["test_id"] = 2202
    elif fault == "summary":
        raw["summary"]["passed"] -= 1
    elif fault == "wrong_name":
        raw["results"][4]["name"] = "pressure_target_cycle"
    elif fault == "wrong_run":
        raw["results"][4]["run_id"] = 8
    else:
        raw["profile"] = "SAFE"
    with pytest.raises(ValueError):
        inspect_full(raw)


def test_metric_policy_is_per_channel_and_keeps_failure_elsewhere():
    raw = suite()
    for row in raw["results"][4:6]:
        row["metrics"]["err_max"] = 8
    result = inspect_full(raw)
    assert len(result["review"]) == 1 and "err_max" in result["review"][0]
    assert result["source_counts"]["failed"] == 0
    other = suite(False)
    other["results"][0]["pass"] = False
    other["summary"]["failed"] = 1
    other["summary"]["passed"] -= 1
    assert inspect_full(other)["failures"] == ["Original failure 1001"]


def test_assessment_cli(tmp_path, monkeypatch, capsys):
    f = tmp_path / "factory.json"
    f.write_text(json.dumps(suite(False)))
    monkeypatch.setattr(sys, "argv", ["assessment", "--full", str(f)])
    assert assessment.main() == 0
    report = json.loads(capsys.readouterr().out)
    assert not report["retirement_approved"]
    assert report["full"][0]["sha256"] == hashlib.sha256(f.read_bytes()).hexdigest()
    raw = suite(False)
    raw["results"][0]["pass"] = False
    raw["summary"].update(passed=27, failed=1)
    f.write_text(json.dumps(raw))
    assert assessment.main() == 1
    assert json.loads(capsys.readouterr().out)["status"] == "failed"
    raw["results"][0]["pass"] = True
    next(r for r in raw["results"] if r["test_id"] == 2001)["pass"] = False
    with pytest.raises(ValueError, match="home prerequisite"):
        inspect_full(raw)
    monkeypatch.setattr(sys, "argv", ["assessment", "--full", str(f), "--full", str(f)])
    assert assessment.main() == 1
    assert "Repeated" in json.loads(capsys.readouterr().out)["error"]


def test_matched_train_comparison_retains_review(tmp_path, monkeypatch):
    # Exercise the extra histogram analysis after the existing verifier.
    sources = {}
    for name, mean, count in (("old", 31000, 18), ("new", 30000, 23)):
        folder = tmp_path / name
        folder.mkdir()
        log = perf_data([1, 2, 3], 200).replace(
            "n=399 us=25000,25000,25000 bins=0,0,0,0,399,0",
            f"n=399 us=25050,{mean},95000 bins=0,0,0,0,{399-count},{count}").encode()
        (folder / "pressure-performance.log").write_bytes(log)
        sources[folder] = dict(status="review", review=["peak"], source="archived", original="passed",
                               observed=dict(perf=dict(adjacent=dict(mean_us=mean, max_us=95000))),
                               inputs={"pressure-performance.log": hashlib.sha256(log).hexdigest()},
                               transaction=name, plan_sha256="plan", image="image", peaks_us={})
    monkeypatch.setattr(assessment, "replay", lambda case, folder: sources[folder])
    old, new = sources
    result = assessment.compare_trains(old, new)
    assert result["candidate"]["over_50_ms"] == 23 and result["reference"]["over_50_ms"] == 18
    assert result["gaps_over_75_ms"] is None and result["longest_gap_cause"] is None
    assert result["rate_change_percent"] == pytest.approx(100 / 30)
    for source, count in zip((sources[old], sources[new]), (2, 4)):
        source["peak_windows"] = {"adjacent": {"over": count}}
    measured = assessment.compare_trains(old, new)
    assert measured["reference"]["gaps_over_75_ms"] == 2 and measured["gaps_over_75_ms"] == 4
    assert measured["longest_gap_cause"] is None
    monkeypatch.setattr(sys, "argv", ["assessment", "--trains", str(old), str(new)])
    assert assessment.main() == 2
    with pytest.raises(ValueError):
        assessment.compare_trains(old, old)
    original = sources[new]
    for change in (dict(image="other"), dict(plan_sha256="other"), dict(source="synthetic"),
                   dict(status="failed"), dict(inputs={"pressure-performance.log": "0" * 64})):
        sources[new] = dict(original, **change)
        with pytest.raises(ValueError):
            assessment.compare_trains(old, new)


def test_short_reference_verifies_timers_and_handles_counter_wrap(report):
    peaks = short_reference(report)
    assert peaks["adjacent"]["count"] == 19
    assert peaks["adjacent"]["maximum_us"] == 25000
    assert peaks["print"]["maximum_us"] == peaks["refuel"]["maximum_us"] == 50000
    report["results"][-1]["metrics"]["done"] = 0
    with pytest.raises(ValueError):
        short_reference(report)


def test_bounded_peak_windows_reproduce_full_series_and_preserve_both_legs(report):
    pulses = []
    ticks = 2**32 - 13001
    for i in range(400):
        ticks = (ticks + {12: 75000, 13: 35000, 389: 94981}.get(i, 30000)) % (2**32)
        row = dict(report["results"][4 + i % 20]["metrics"], start_us=ticks)
        pulses.append(row)
    assert SAMPLE.size == 20
    peaks = peak_windows(iter(pulses), pairs=200)
    for name, values in (("adjacent", pulses), ("print", pulses[::2]), ("refuel", pulses[1::2])):
        intervals = [(b["start_us"] - a["start_us"]) % (2**32) for a, b in zip(values, values[1:])]
        assert peaks[name]["count"] == len(intervals)
        assert peaks[name]["maximum_us"] == max(intervals)
        assert peaks[name]["over"] == sum(n > (75000 if name == "adjacent" else 110000) for n in intervals)
    assert [s["ordinal"] for s in peaks["refuel"]["ending_pulses"]] == [389, 390]
    assert peaks["adjacent"]["over"] == 1
    assert peaks["refuel"]["over"] == 1


@pytest.mark.parametrize("change", [dict(reg_ms=65536), dict(done=0), dict(start_age=21),
                                    dict(start_us=-1), dict(ch=0), dict(mask=0), dict(fresh=0)])
def test_peak_experiment_rejects_bad_or_missing_samples(report, change):
    rows = [r["metrics"] for r in report["results"][4:]]
    with pytest.raises(ValueError):
        peak_windows(rows[:-1], pairs=10)
    rows[-1].update(change)
    with pytest.raises(ValueError):
        peak_windows(rows, pairs=10)
