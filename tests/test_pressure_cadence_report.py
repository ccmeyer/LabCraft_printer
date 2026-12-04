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
    assert result["channels"]["print"] == dict(starts=10, worst_schedule_slip_ms=14, worst_nominal_slip_ms=14, max_start_age_ms=5,
        freshness_only_holds=1, freshness_only_ms=3, fresh_but_unready_ms=115, overlapping_or_unknown_ms=2)
    assert result["channels"]["refuel"]["fresh_but_unready_ms"] == 120


def test_rebased_schedule_preserves_delay_from_requested_cadence(report):
    for row in report["results"][10:]:
        for stamp in ("first", "due", "start"):
            row["metrics"][stamp] += 160
    result = analyze(report)
    assert result["channels"]["refuel"]["worst_schedule_slip_ms"] == 14
    assert result["channels"]["refuel"]["worst_nominal_slip_ms"] == 174


def test_open_air_repressurization_can_take_seconds(report):
    # One slow recovery delays the remaining train. Its sample at the timer start is fresh.
    for i, row in enumerate(report["results"][4:]):
        for stamp in (("start",) if i == 0 else ("first", "due", "start")):
            row["metrics"][stamp] = (row["metrics"][stamp] + 7000) % (2**32)
    report["results"][4]["metrics"]["reg_ms"] += 7000
    result = analyze(report)["channels"]["print"]
    assert result["fresh_but_unready_ms"] == 7120
    assert result["max_start_age_ms"] == 5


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
