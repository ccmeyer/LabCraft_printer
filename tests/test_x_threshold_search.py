"""Native-serial X search simulation and boundary checks. No hardware I/O."""
from uuid import uuid4

import pytest

from tools import hil_pilot_contract as contract
from tools import y_threshold_search as policy
from tools.qualification import driver1_y_report as report, driver1_y_run as run
from test_driver1_y_run import SimulatedBoard


def contact_lines(offset, ref, *, source="X-right PE2 DIAG", rate=2000, seq=9, trial=2, setting=24):
    raw = 3180
    cap = 2000 if rate == 2000 else 2500
    x = raw + offset
    elapsed = round(offset*1e6/rate)
    after = round((offset-ref)*1e6/rate) if ref and offset >= ref else 0xffffffff
    reason = "no DIAG at edge cap" if source == "guard" else source
    return [f"[XSearch] pair={trial} right={setting} left={setting} counts=254,1/4,1/4,7 ref={ref or 0} cap={cap}",
            f"[XSearch] armed seq={seq} SGTHRS={setting} TCOOLTHRS=1000", f"[Driver1Y] dispatch=xy seq={seq}",
            f"[DualX] dispatch={seq} depth=1 accepted={seq+1} retired={seq-1}",
            f"[XSearch] speed seq={seq} right={round(1500000/rate)} left={round(1500000/rate)} stealth=1",
            f"[XTiming] seq={seq} raw={raw} confirmed={raw+round(rate*.015)} hz={rate} switch_us={elapsed} contact_us={after}",
            "[DualX] inhibited xr=1 xl=1 y=1",
            f"[Driver1Y] {source} timer-stop seq={seq} x={x} y={round(x*256/6160)}",
            f"[Driver1Y] fault={reason}; position invalid; reset and re-home required"]


class XBoard(SimulatedBoard):
    def __init__(self, fault):
        super().__init__(fault)
        self.contacts = 0
        self.ref = policy.XFrameSearch.reference

    def flush(self, *args):
        if self.contacts and self.seq == self.measure+1 and not self.free:
            self.queue.clear()
            self.status(self.seq, self.seq-2, self.seq, self.seq, 0, 1)
        else:
            super().flush(*args)

    def gate(self, stage, token):
        receipt = super().gate(stage, token)
        if stage == "x-search-reference" and self.fault == "unwitnessed":
            raise ValueError("operator did not witness square contact")
        return receipt

    def search_commands(self, decoded):
        op, seq, args = decoded[0]
        if op == run.wire.CMD_SELFTEST_START:
            self.number = 1 + (args[2] & 0xfff)//64
            super().search_commands(decoded)
            self.log[-1] = self.log[-1].replace("[YSearch]", "[XSearch]")
            return
        if op in (run.HOME_X, run.HOME_Y, run.SET_MAX_SPEED):
            return super().search_commands(decoded)
        if op == 2:
            assert args == (1, 3200, 1000)
            self.pos[0] += 3200
            self.log.append("[YFixture] inputs=0")
        else:
            assert op == run.ABS_XY
            if len(decoded) == 2:
                assert args == (-2960, 7744, self.rate) and decoded[1][0] == 2
                assert decoded[1][2] == (1, 50, 2000)
                self.status(seq, seq-1, seq+1, seq-1, 1, 0)
                source = ("X-right PE2 DIAG", "X-left PE3 DIAG", "both X DIAG")[self.contacts % 3]
                if self.fault == "wrong source":
                    source = "PG15"
                offset = 1143
                cap = 2000 if self.rate == 2000 else 2500
                if self.rate == 7589 and self.threshold == 24 and self.fault == "late fast at 24":
                    offset = 2140
                elif self.rate == 7589 and self.threshold == 24 and self.fault == "fast miss at 24":
                    offset, source = cap, "guard"
                elif self.fault == "spread":
                    offset = self.ref+1
                elif self.threshold == 24 and self.fault == "contact miss at 24":
                    offset, source = cap, "guard"
                elif self.threshold < 24 and self.fault == "miss below 24":
                    offset, source = cap, "guard"
                evidence = contact_lines(offset, self.ref, source=source,
                                         rate=self.rate, seq=seq, trial=self.number, setting=self.threshold)
                if self.fault == "mismatched speed" and self.rate == 7589:
                    evidence[5] = evidence[5].replace("hz=7589", "hz=7860")
                self.log.extend(row for row in evidence if not (self.fault == "missing speed" and "speed seq" in row))
                self.contacts += 1
                self.status(seq+1, seq-1, seq+1, seq+1, 0, 1)
                return
            if seq == self.measure:
                assert self.free and args == (1840, 7744, self.rate)
                rows = contact_lines(880, self.ref, rate=self.rate, seq=seq, trial=self.number, setting=self.threshold)
                self.log.extend([rows[0].replace("/4,1/", "/4,2/") if self.fault == "alias" else rows[0],
                                 rows[1], rows[2], rows[4], f"[XClear] seq={seq} hz={7300 if self.fault == 'mismatched speed' and self.rate == 7589 else self.rate}"])
            else:
                self.log.append(f"[Driver1Y] dispatch=xy seq={seq}")
                if self.fault == "free trip at 24" and self.threshold == 24 and args == (3920, 8000, 40000):
                    self.log.extend(["[DualX] inhibited xr=1 xl=1 y=1",
                                     f"[Driver1Y] X-right PE2 DIAG timer-stop seq={seq} x=695 y=0",
                                     "[Driver1Y] fault=X-right PE2 DIAG; position invalid; reset and re-home required"])
                    self.status(seq, seq-1, seq, seq, 0, 1)
                    return
            self.pos = list(args[:2])
        self.status(seq, seq, seq, seq, 0, 0)


def test_search_requires_its_own_grant_and_accepts_no_host_gap():
    session = str(uuid4())
    req = dict(x_threshold_search=True, attended_driver1_id=session, bench_mode=True,
               attended_confirmation=contract.X_SEARCH_CONFIRMATION)
    assert contract.fixture_grant("attended-driver1", req) == session
    for changed in (dict(dual_x_proof=True), dict(driver1_frame_gap_edges=960),
                    dict(driver1_threshold_search=True), dict(attended_confirmation=contract.DUAL_X_CONFIRMATION)):
        with pytest.raises(ValueError):
            contract.fixture_grant("attended-driver1", dict(req, **changed))


def test_previous_scope_and_before_extension_binary_do_not_admit_extended_search():
    previous_phrase = "I authorize the attended dual-X home-side frame threshold search on LC-001 with motor power initially off"
    previous_image = "d8e8929386be6dcd47c971b4a4483df473f369084032928c06109a5273854e18"
    request = dict(x_threshold_search=True, attended_driver1_id=str(uuid4()), bench_mode=True,
                   attended_confirmation=previous_phrase)
    with pytest.raises(ValueError):
        contract.fixture_grant("attended-driver1", request)
    assert previous_image not in contract.driver1_images(True, False)
    assert previous_image in contract.driver1_images(False, True)


@pytest.mark.parametrize("rate", [2000, 7589])
@pytest.mark.parametrize("after,outcome", [(-1,"early"), (0,"inconclusive"), (63,"inconclusive"),
                                           (64,"hit"), (160,"hit"), (161,"hit"), (319,"hit"), (320,"hit"), (321,"late"), (1000,"late")])
def test_physical_window_and_commanded_edge_budget(rate, after, outcome):
    search = policy.XFrameSearch()
    search.rate = rate
    ref = search.reference
    receipt = report.score_x_contact(contact_lines(ref+after, ref, rate=rate), 9, search, policy.Trial(2,24,"contact"))
    assert (receipt["result"], receipt["edges_after_expected_contact"]) == (outcome, after)
    assert receipt["minimum_edges_after_contact"] == ref + after - search.last_contact


@pytest.mark.parametrize("rate,limit", [(2000,2000), (7589,2500)])
def test_only_verified_guard_at_limit_is_a_miss(rate, limit):
    search = policy.XFrameSearch()
    ref, search.rate = search.reference, rate
    pull = policy.Trial(2,24,"contact")
    assert report.score_x_contact(contact_lines(limit, ref, rate=rate, source="guard"), 9, search, pull)["result"] == "miss"
    for offset,source in ((limit-1,"guard"),(limit+1,"guard"),(limit+1,"both X DIAG"),(1143,"PG15")):
        with pytest.raises(ValueError):
            report.score_x_contact(contact_lines(offset, ref, rate=rate, source=source), 9, search, pull)
    assert report.score_x_contact(contact_lines(limit, ref, rate=rate), 9, search, pull)["result"] == "late"
    lines = contact_lines(limit, ref, rate=rate)
    lines[-1] = lines[-1].replace("X-right PE2 DIAG","no DIAG at edge cap")
    with pytest.raises(ValueError):
        report.score_x_contact(lines, 9, search, pull)


@pytest.mark.parametrize("damage", ["[XSearch] speed", "[XTiming]", "[DualX] inhibited", "[DualX] dispatch", "[XSearch] pair"])
def test_missing_witness_never_qualifies(damage):
    search = policy.XFrameSearch()
    lines = [line for line in contact_lines(1143,search.reference) if not line.startswith(damage)]
    with pytest.raises(ValueError):
        report.score_x_contact(lines, 9, search, policy.Trial(2,24,"contact"))


def simulate(*, minimum, false_at=25):
    search = policy.XFrameSearch()
    while trial := search.next:
        if trial.fixture == "free":
            result = "early" if trial.threshold >= false_at else "clear"
        else:
            result = "miss" if trial.threshold < minimum else "hit"
        search.record_result(trial, result, result in ("early","hit"), rate=search.rate)
    assert len(search.history) <= 20
    return search


def test_descends_and_verifies_lowest_screened_at_both_rates():
    search = simulate(minimum=20)
    assert [r["threshold"] for r in search.history[:5]] == [24,24,24,24,20]
    assert search.candidate == 20 and search.status == "qualified"
    for rate in (2000,7589):
        assert search.counts_at(20,rate,"clear") >= 2
        assert search.counts_at(20,rate,"hit") >= 5


def test_lower_miss_brackets_below_24_and_free_trip_lowers_sensitivity():
    assert simulate(minimum=22).candidate == 22
    assert simulate(minimum=24).candidate == 24
    assert simulate(minimum=20,false_at=24).candidate == 20
    assert simulate(minimum=25).candidate is None
    assert simulate(minimum=24,false_at=24).candidate is None

def test_extended_range_brackets_false_stops_and_exhausts_without_replaying():
    assert simulate(minimum=25, false_at=26).candidate == 25
    assert simulate(minimum=27, false_at=29).candidate == 27
    search = simulate(minimum=49, false_at=49)
    assert search.candidate is None
    assert max(row["threshold"] for row in search.history) == 48
    assert search.status == "no_qualified_setting"
