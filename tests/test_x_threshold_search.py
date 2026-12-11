"""Native-serial X search simulation and boundary checks. No hardware I/O."""
from uuid import uuid4

import pytest

from tools import hil_pilot_contract as contract
from tools import y_threshold_search as policy
from tools.qualification import driver1_y_report as report, driver1_y_run as run
from test_driver1_y_run import SimulatedBoard


def contact_lines(offset, ref, *, source="X-right PE2 DIAG", rate=2000, seq=9, trial=2, setting=24):
    raw = 3180
    cap = ref + 128 if ref else 1248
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
            f"[Driver1Y] {source} timer-stop seq={seq} x={x} y={round(x*256/5160)}",
            f"[Driver1Y] fault={reason}; position invalid; reset and re-home required"]


class XBoard(SimulatedBoard):
    def __init__(self, fault):
        super().__init__(fault)
        self.contacts = 0
        self.ref = None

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
            assert args == (1, 2400, 1000)
            self.pos[0] += 2400
            self.log.append("[YFixture] inputs=0")
        else:
            assert op == run.ABS_XY
            if len(decoded) == 2:
                assert args == (-1960, 7744, self.rate) and decoded[1][0] == 2
                assert decoded[1][2] == (1, 50, 2000)
                self.status(seq, seq-1, seq+1, seq-1, 1, 0)
                offsets = [880, 940 if self.fault == "spread" else 891, 887]
                source = ("X-right PE2 DIAG", "X-left PE3 DIAG", "both X DIAG")[self.contacts % 3]
                if self.fault == "wrong source":
                    source = "PG15"
                offset = offsets[self.contacts] if self.contacts < 3 else self.ref + (32 if self.contacts % 2 else -32)
                if self.threshold == 24 and self.fault == "contact miss at 24":
                    offset, source = 1248, "guard"
                elif self.threshold == 24 and self.fault == "late acquisition at 24":
                    offset = 1143
                evidence = contact_lines(offset, self.ref, source=source,
                                         rate=self.rate, seq=seq, trial=self.number, setting=self.threshold)
                self.log.extend(row for row in evidence if not (self.fault == "missing speed" and "speed seq" in row))
                if self.ref is not None or offset <= policy.XFrameSearch.MAX_REFERENCE:
                    self.contacts += 1
                if self.contacts == 3:
                    self.ref = 887
                self.status(seq+1, seq-1, seq+1, seq+1, 0, 1)
                return
            if seq == self.measure:
                assert self.free and args == (2840, 7744, self.rate)
                rows = contact_lines(880, self.ref, rate=self.rate, seq=seq, trial=self.number, setting=self.threshold)
                self.log.extend([rows[0].replace("/4,1/", "/4,2/") if self.fault == "alias" else rows[0],
                                 rows[1], rows[2], rows[4], f"[XClear] seq={seq} hz={self.rate}"])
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


@pytest.mark.parametrize("after,result,accurate", [(-33, "early", False), (-32, "hit", True),
    (0, "hit", True), (32, "hit", True), (33, "hit", False), (64, "hit", False), (65, "late", False)])
@pytest.mark.parametrize("rate", [2000, 7589])
def test_frozen_reference_edges_and_elapsed_time(after, result, accurate, rate):
    search = policy.XFrameSearch()
    search.reference, search.rate = 887, rate
    row = report.score_x_contact(contact_lines(887+after, 887, rate=rate), 9, search, policy.Trial(2, 24, "contact"))
    assert (row["result"], row["within_contact_tolerance"]) == (result, accurate)


def test_cutoff_only_and_invalid_evidence_cannot_learn_contact():
    search = policy.XFrameSearch()
    trial = policy.Trial(2, 24, "contact")
    assert report.score_x_contact(contact_lines(1248, None, source="guard"), 9, search, trial)["result"] == "miss"
    for offset, source in ((1248, "X-left PE3 DIAG"), (1249, "both X DIAG"), (1143, "guard"), (1143, "PG15")):
        with pytest.raises(ValueError):
            report.score_x_contact(contact_lines(offset, None, source=source), 9, search, trial)
    assert search.reference is None
    for original, damaged in (("confirmed=3210", "confirmed=3181"), ("hz=2000", "hz=1000"),
                              ("switch_us=440000", "switch_us=200"), ("inhibited xr=1", "inhibited xr=0"),
                              ("right=24 left=24", "right=24 left=20"), (" x=4060", " x=3180"),
                              ("depth=1", "depth=0"), ("ref=0", "ref=960")):
        rows = [s.replace(original, damaged) for s in contact_lines(880, None)]
        with pytest.raises(ValueError):
            report.score_x_contact(rows, 9, search, trial)


@pytest.mark.parametrize("offset,outcome", [(1120, "reference_sample"), (1121, "late"),
                                           (1143, "late"), (1247, "late")])
def test_late_acquisition_trips_retune_without_calibrating(offset, outcome):
    search = policy.XFrameSearch()
    search.record_result(search.next, "clear", False)
    row = report.score_x_contact(contact_lines(offset, None), 9, search, search.next)
    assert (row["result"], row["edges_after_crossing"], row["cutoff_edges"]) == (outcome, offset, 1248)
    search.record_result(search.next, row["result"], row["diag"], edges_after_crossing=offset)
    assert search.reference is None and search.hits == 0
    if outcome == "late":
        assert search.samples == [] and not row["within_contact_tolerance"]
        assert (search.next.threshold, search.next.fixture, search.rate) == (27, "free", 2000)
    else:
        assert search.samples == [1120] and search.next.fixture == "contact"


@pytest.mark.parametrize("missing", ["[XSearch] speed", "[DualX] inhibited", "[XTiming]", "[DualX] dispatch"])
def test_incomplete_late_acquisition_evidence_cannot_retune(missing):
    search = policy.XFrameSearch()
    search.record_result(search.next, "clear", False)
    lines = [line for line in contact_lines(1143, None) if not line.startswith(missing)]
    with pytest.raises(ValueError):
        report.score_x_contact(lines, 9, search, search.next)
    assert (search.next.number, search.next.threshold, search.next.fixture) == (2, 24, "contact")


def test_search_requires_its_own_grant_and_accepts_no_host_gap():
    session = str(uuid4())
    req = dict(x_threshold_search=True, attended_driver1_id=session, bench_mode=True,
               attended_confirmation=contract.X_SEARCH_CONFIRMATION)
    assert contract.fixture_grant("attended-driver1", req) == session
    for changed in (dict(dual_x_proof=True), dict(driver1_frame_gap_edges=960),
                    dict(driver1_threshold_search=True), dict(attended_confirmation=contract.DUAL_X_CONFIRMATION)):
        with pytest.raises(ValueError):
            contract.fixture_grant("attended-driver1", dict(req, **changed))

def test_shorter_observed_gap_replaces_estimate_and_never_drifts():
    search = policy.XFrameSearch()
    search.record_result(search.next, "clear", False)
    for offset in (632, 568, 600):
        evidence = report.score_x_contact(contact_lines(offset, None, trial=search.next.number), 9, search, search.next)
        assert evidence["result"] == "reference_sample"
        search.record_result(search.next, evidence["result"], evidence["diag"],
                             edges_after_crossing=evidence["edges_after_crossing"])
    assert (search.reference, search.hits, search.next.fixture) == (600, 0, "free")
    assert report.score_x_contact(contact_lines(728, 600, source="guard"), 9, search,
                                  policy.Trial(2, 24, "contact"))["result"] == "miss"
    assert search.reference == 600


def test_acquisition_miss_rescreens_both_drivers_and_budget_cannot_pass():
    search = policy.XFrameSearch()
    search.record_result(search.next, "clear", False)
    evidence = report.score_x_contact(contact_lines(1248, None, source="guard"), 9, search, search.next)
    search.record_result(search.next, evidence["result"], evidence["diag"])
    assert (search.next.threshold, search.next.fixture) == (27, "free")
    assert not search.reference and not search.samples
    search.record_result(search.next, "early", True)
    assert (search.next.threshold, search.next.fixture) == (25, "free")
    while search.next:
        trial = search.next
        if trial.fixture == "free":
            search.record_result(trial, "clear", False)
        elif search.reference is None:
            search.record_result(trial, "reference_sample", True, edges_after_crossing=900)
        else:
            search.record_result(trial, "hit", True)
    assert len(search.history) == 20 and search.status == "pull_limit" and search.candidate is None


def test_fast_late_contact_resets_qualification_and_preserves_witnessed_reference():
    search = policy.XFrameSearch()
    search.record_result(search.next, "clear", False)
    for offset in (887, 881, 891):
        search.record_result(search.next, "reference_sample", True, edges_after_crossing=offset)
    while search.rate == search.SLOW or search.next.fixture == "free":
        clear = search.next.fixture == "free"
        search.record_result(search.next, "clear" if clear else "hit", not clear)
    late = report.score_x_contact(contact_lines(887+65, 887, rate=search.rate, trial=search.next.number),
                                  9, search, search.next)
    search.record_result(search.next, late["result"], late["diag"])
    assert (search.rate, search.hits, search.reference) == (2000, 0, 887)
    assert (search.next.threshold, search.next.fixture) == (27, "free")


def test_setting_change_requires_three_new_calibration_samples():
    search = policy.XFrameSearch()
    search.record_result(search.next, "clear", False)
    search.record_result(search.next, "reference_sample", True, edges_after_crossing=800)
    search.record_result(search.next, "miss", False)
    assert search.samples == [] and search.next.threshold == 27
    search.record_result(search.next, "clear", False)
    for offset in (887, 881, 891):
        assert search.reference is None
        search.record_result(search.next, "reference_sample", True, edges_after_crossing=offset)
    assert search.reference == 887 and search.samples == [887, 881, 891]


@pytest.mark.parametrize("first_false,expected", [(1, None), (30, None), (24, 23)])
def test_search_exhausts_inconsistent_bounds_or_finds_narrow_interval(first_false, expected):
    search = policy.XFrameSearch()
    attempted = set()
    while search.next:
        trial = search.next
        setting = trial.threshold
        assert 1 <= setting < 30
        if trial.fixture == "free":
            assert setting not in attempted
            attempted.add(setting)
        if setting >= first_false:
            search.record_result(trial, "early", True)
        elif trial.fixture == "free":
            search.record_result(trial, "clear", False)
        elif expected is not None and setting == expected:
            break
        else:
            search.record_result(trial, "miss", False)
    if expected is None:
        assert search.status == "no_qualified_setting" and search.candidate is None
    else:
        assert (trial.threshold, trial.fixture) == (expected, "contact")
