import pytest

from tools.pressure_cadence_report import analyze


@pytest.fixture
def report():
    def row(test_id, metrics):
        names = {1006: "fw_build_info", 1041: "crash_record_retained_safe", 2148: "pressure_home",
                 2104: "pressure_recovery_trace_dual_interleaved"[:32]}
        return {"test_id": test_id, "name": names.get(test_id, "queued_pulse"),
                "metrics": metrics, "pass": True}

    stamp = "Dec  3 2026 08:01:10"
    rows = [row(1006, {"build_epoch": stamp, "version_len": len(stamp)}), row(1041, {"boot": 5}), row(2148, {"channels": 2}),
            row(2104, dict(idle=1, count=20, complete=1, p_setup=1380, r_setup=730, limit="none"))]
    for i in range(20):
        due = (2**32 - 40 + i * 25) % (2**32)
        rows.append(row(2150 + i, dict(ch=i % 2, due=due, first=due, age=3, valid=1,
                                      start=(due + 14) % (2**32), start_age=5, fresh=1, mask=3,
                                      start_us=(2**32 - 12000 + i * 25000) % (2**32), done=1,
                                      other_ms=2, reg_ms=12, stale_ms=0, mixed_ms=0)))
    checks = [{"name": k, "pass": True, "details": {"run_id": 23}}
              for k in ("hello_ack", "selftest_start_ack", "goodbye_ack", "goodbye_done")]
    checks[1]["details"].update(transport_mode="queue_ack", reason="ok", seq32=1, observed_seq32=1)
    checks[3]["details"]["observed_seq32"] = 23
    return {"results": rows, "summary": dict(total=24, passed=24, failed=0), "profile": "FULL",
            "run_id": 23, "aborted": False, "host_checks": checks}


def test_cadence_accounts_for_waits_and_clock_wrap(report):
    report["results"][4]["metrics"].update(mask=15, stale_ms=3, mixed_ms=2, reg_ms=7)
    result = analyze(report)
    assert result["min_start_gap_us"] == 25000 and result["completed_timers"] == 20
    assert result["channels"]["print"] == dict(starts=10, worst_schedule_slip_ms=14, worst_nominal_slip_ms=14, max_start_age_ms=5,
        freshness_only_holds=1, freshness_only_ms=3, fresh_but_unready_ms=115, overlapping_or_unknown_ms=2)
    assert result["channels"]["refuel"]["fresh_but_unready_ms"] == 120


def test_rebased_schedule_preserves_delay_from_requested_cadence(report):
    for row in report["results"][10:]:
        row["metrics"]["start_us"] += 160000
        for stamp in ("first", "due", "start"):
            row["metrics"][stamp] += 160
    result = analyze(report)
    assert result["channels"]["refuel"]["worst_schedule_slip_ms"] == 14
    assert result["channels"]["refuel"]["worst_nominal_slip_ms"] == 174


def test_open_air_repressurization_can_take_seconds(report):
    # One slow recovery delays the remaining train. Its sample at the timer start is fresh.
    for i, row in enumerate(report["results"][4:]):
        row["metrics"]["start_us"] = (row["metrics"]["start_us"] + 7000000) % (2**32)
        for stamp in (("start",) if i == 0 else ("first", "due", "start")):
            row["metrics"][stamp] = (row["metrics"][stamp] + 7000) % (2**32)
    report["results"][4]["metrics"]["reg_ms"] += 7000
    result = analyze(report)["channels"]["print"]
    assert result["fresh_but_unready_ms"] == 7120
    assert result["max_start_age_ms"] == 5


@pytest.mark.parametrize("index,refuel_ms,print_ms", [(10, 26699, 26699), (16, 26844, 26846), (18, 8283, 8283)])
def test_lc001_rejects_captured_refuel_to_print_gaps(report, index, refuel_ms, print_ms):
    # Millisecond observations from 32f4e34b and 8e25a2e6. Reconstruct at the stated tick and
    # also test the largest possible gap within ordinary tick quantization.
    rows = report["results"][4:]
    for i, row in enumerate(rows):
        m = row["metrics"]
        m["start"] = refuel_ms + (i - index + 1) * 25
        m["due"] = m["first"] = m["start"] - 14
        m["start_us"] = m["start"] * 1000
    target = rows[index]["metrics"]
    target["start"] = print_ms
    target["first"] = target["due"] = print_ms - 14
    for offset in (0, 999):
        target["start_us"] = print_ms * 1000 + offset
        with pytest.raises(ValueError, match=f"spacing before pulse {index + 1}"):
            analyze(report)


@pytest.mark.parametrize("field,value", [("start_us", None), ("done", None), ("done", 0),
                                         ("done", True), ("start_us", 0), ("start", None), ("start", "123")])
def test_final_timer_requires_rollover_and_clock_evidence(report, field, value):
    m = report["results"][-1]["metrics"]
    if value is None:
        del m[field]
    else:
        m[field] = value
    with pytest.raises(ValueError):
        analyze(report)


def test_microsecond_clock_cannot_hide_a_short_gap(report):
    m = report["results"][-1]["metrics"]
    m["start_us"] -= 1
    with pytest.raises(ValueError, match="spacing"):
        analyze(report)
    m["start_us"] += 5000
    with pytest.raises(ValueError, match="clocks"):
        analyze(report)


def test_failed_firmware_verdict_keeps_the_failing_transition(report):
    pulse = report["results"][4 + 18]
    pulse["pass"] = False
    pulse["metrics"]["start_us"] = report["results"][4 + 17]["metrics"]["start_us"]
    report["summary"].update(passed=23, failed=1)
    with pytest.raises(ValueError, match=r"refuel 18 .* to print 19 .*\(0 us\)"):
        analyze(report)


def test_only_refuel_can_prepare_two_ticks_early(report):
    for row in report["results"][4:]:
        m = row["metrics"]
        m.update(first=m["start"] - 2 * m["ch"], due=m["start"], other_ms=2 * m["ch"], reg_ms=0)
    assert analyze(report)["min_start_gap_us"] == 25000
    report["results"][6]["metrics"].update(first=23, other_ms=1)
    with pytest.raises(ValueError):
        analyze(report)


@pytest.mark.parametrize(("index", "change"), [(1, dict(transport_mode="legacy")), (1, dict(observed_seq32=2)),
                                             (0, dict(run_id=24)), (3, dict(observed_seq32=24))])
def test_cadence_requires_correlated_host_checks(report, index, change):
    report["host_checks"][index]["details"].update(change)
    with pytest.raises(ValueError):
        analyze(report)


@pytest.mark.parametrize("change", [dict(fresh=0), dict(start_age=21), dict(ch=1),
                                   dict(mask=1), dict(reg_ms=1), dict(start=5000)])
def test_cadence_rejects_inconsistent_timer_evidence(report, change):
    report["results"][4]["metrics"].update(change)
    with pytest.raises(ValueError):
        analyze(report)


def test_cadence_requires_complete_inventory_and_verified_teardown(report):
    report["results"][3]["metrics"]["idle"] = 0
    with pytest.raises(ValueError):
        analyze(report)
    report["results"][3]["metrics"]["idle"] = 1
    report["results"].pop()
    with pytest.raises(ValueError):
        analyze(report)
