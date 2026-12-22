"""Synthetic observer frames for the offline candidate, never a live permit."""
from hashlib import sha256

import pytest

from tests.fakes.pressure_exit import IDS, IMAGE, capture
from tools import hil_pilot_contract as contract, pressure_performance_log as perf
from tools.qualification import app_pressure_report as app
from tools.qualification.hil import dry, exit_evidence as v5


def decode(data, case="D03", **changed):
    args = dict(image=IMAGE, case=case, boot=75, runs=list(range(1, 7)) if case == "C01" else IDS,
                regulator_session=101 if case in ("C03", "D03") else None)
    return v5.review(data, **(args | changed))


@pytest.fixture
def candidate(monkeypatch):
    monkeypatch.setattr(v5, "BUILD", (sha256(IMAGE).hexdigest(), contract.pilot_build_stamp(IMAGE)))


def test_closed_to_existing_attended_and_synthetic_paths():
    assert contract.SHUTDOWN_REVIEW_BUILD != v5.BUILD
    assert not contract.performance_image(v5.BUILD[0])
    assert contract.reserved_pair_image(v5.BUILD[0])
    assert v5.ORDER == ("C01", "C02", "C03", "C04", "D01+D02", "D03")
    with pytest.raises(ValueError, match="Wrong offline"):
        decode(capture())
    for version, build in ((4, contract.SHUTDOWN_REVIEW_BUILD), (5, v5.BUILD)):
        with pytest.raises(ValueError):
            perf.verify(capture(), IDS, app_pairs=0, recorder_version=version, recorder_build=build)


def test_plan_binding():
    for case, steps in (("C03", app.steps(app.STARTUP)), ("D03", [s.expected for s in dry.plan("D03").stages])):
        commands = [cmd for step in steps for cmd in step.commands]
        index, = [i for i, cmd in enumerate(commands) if cmd[0] == "REFUEL_VACUUM_EXIT"]
        prior = [cmd[1] for cmd in commands[:index] if cmd[0].startswith("REFUEL_VACUUM")][-1]
        assert v5.EXIT[case] == (index+1, prior)
        assert commands[index][1:] == (2075, 0, 0)


@pytest.mark.parametrize("case", v5.ORDER)
def test_fixed_generation_layout(candidate, case):
    raw = capture(case)
    report = decode(raw, case)
    assert report["status"] == "review" and report["physical_qualification"] is False
    assert report["sha256"] == sha256(raw).hexdigest()
    for gen, session in enumerate(report["sessions"], 1):
        assert session["shutdown"]["image_sha256"] == v5.BUILD[0]
        assert session["recorder_version"] == 5
        record = session["vacuum_exit"]
        if case in v5.EXIT and gen == 2:
            assert record["sample_ids"] == [4294967295, 0, 1, 154]
            assert record["reset_elapsed_ms"] == 520
            assert record["restored"] == 2075 and record["settle_ticks"] == 1000
        else:
            assert record is None


def test_submillisecond_read_is_legal_and_serial_fences_same_tick_start(candidate):
    data = capture("C03").replace(b"ms=5,6", b"ms=0,6").replace(b"ms=15,16", b"ms=15,15")
    assert decode(data, "C03")["sessions"][1]["vacuum_exit"]["samples"][1]["end_ms"] == 15


def test_board_same_tick_requires_first_serial_and_distinct_pair_ticks(candidate):
    # The qualifying pair can start precisely at the request, including
    # completing its first acquisition on tick zero.
    raw = capture("C03").replace(b"ms=5,6", b"ms=0,0").replace(b"ms=15,16", b"ms=9,10").replace(
        b"ms=25,26", b"ms=19,20").replace(b"ms=1555,1556", b"ms=1549,1550")
    assert decode(raw, "C03")["sessions"][1]["vacuum_exit"]["samples"][0]["end_ms"] == 0
    for other in (raw.replace(b"fence=4294967294", b"fence=4294967293"),
                  raw.replace(b"ms=9,10", b"ms=0,0")):
        with pytest.raises(ValueError):
            decode(other, "C03")


def test_travel_floor_and_prevent_overlap(candidate):
    raw = capture()
    for bad in (raw.replace(b"observed=550", b"observed=31"),
                raw.replace(b"ms=60500", b"ms=77931")):
        with pytest.raises(ValueError, match="Impossible reset travel|pre-vent R"):
            decode(bad)
    # A slower observation and a legitimate matching overlap are allowed.
    overlap = raw.replace(b"ms=60500", b"ms=77928").replace(b"raw=1640 vacuum=0", b"raw=2075 vacuum=0")
    assert decode(overlap)["sessions"][1]["vacuum_exit"]["raw"][-1] == 2075


def test_evidence_cannot_move_between_cases(candidate):
    for case, other in (("C03", "D03"), ("D03", "C03"), ("C03", "D01+D02"), ("C04", "D03"),
                        ("D01+D02", "C03"), ("D01+D02", "C04")):
        with pytest.raises(ValueError):
            decode(capture(case), other)
    with pytest.raises(perf.RejectedSamples):
        decode(capture("C02", spike=True), "C02")


@pytest.mark.parametrize("changed", [
    dict(image=IMAGE + b"x"), dict(image=IMAGE.replace(b"59", b"58")), dict(case="D12"),
    dict(boot=76), dict(boot=True), dict(runs=[11, 12, 23]), dict(runs=[11, 23]),
    dict(runs=[11, 23, 23]), dict(regulator_session=None), dict(regulator_session=True),
    dict(regulator_session=23), dict(regulator_session=2**32),
])
def test_wrong_independent_evidence(candidate, changed):
    with pytest.raises(ValueError):
        decode(capture(), **changed)


@pytest.mark.parametrize("old,new", [
    ("v=5", "v=4"), ("flags=0", "flags=128"), ("boot=75 count=0", "boot=76 count=0"),
    ("count=1", "count=2"), ("count=1", "count=0"), ("count=0", "count=1"),
    ("seq=9", "seq=13"), ("ms=60500", "ms=100"), ("ms=60500", "ms=79999"),
    ("prior=764", "prior=1638"), ("saved=2075", "saved=1638"), ("continuity=3", "continuity=4294967296"),
    ("fence=4294967294", "fence=4294967295"), ("serial=0", "serial=1"), ("raw=1634", "raw=1629"),
    ("ms=15,16", "ms=15,14"), ("ms=25,26", "ms=17,26"), ("slot=2", "slot=1"),
    ("read id=23", "read id=11"), ("vacuum=0", "vacuum=1"), ("reason=0", "reason=2"),
    ("serial=1 ", "serial=2 "), ("raw=1639", "raw=1889"), ("raw=1640", "raw=7001"),
    ("switch=18", "switch=12000"), ("handoff=0", "handoff=1"), ("open=28", "open=24"),
    ("high=1", "high=0"), ("rate=40000", "rate=20000"), ("timeout=4488", "timeout=4489"),
    ("observed=550", "observed=4518"), ("end=500 ", "end=502 "), ("19500,19500", "19500,19499"),
    ("from=20000", "from=19800"), ("low=1", "low=0"), ("waits=50", "waits=49"),
    ("ticks=1000", "ticks=999"), ("ticks=1000", "ticks=1004"), ("ok=1", "ok=0"),
    ("fence=54", "fence=154"), ("fence=54", "fence=42"), ("stage=9", "stage=8"), ("stop=0", "stop=1"), ("fault=0", "fault=4"),
    ("interrupted_travel=0", "interrupted_travel=1"), ("finished=1", "finished=0"),
    ("decision=1561", "decision=1577"), ("latest=154", "latest=153"),
    ("restored=2075", "restored=1638"), ("retired=1", "retired=0"), ("CLOSED", ""),
])
def test_untrusted_rows(candidate, old, new):
    raw = capture()
    assert old.encode() in raw
    with pytest.raises(ValueError):
        decode(raw.replace(old.encode(), new.encode(), 1))
