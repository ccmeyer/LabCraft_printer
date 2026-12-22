"""Synthetic observer frames for the offline candidate, never a live permit."""
from hashlib import sha256

import pytest

from tests.fakes.pressure_log import peak_fixture
from tests.fakes.pressure_shutdown import app_windows, shutdown_log
from tools import hil_pilot_contract as contract, pressure_performance_log as perf
from tools.qualification import app_pressure_report as app
from tools.qualification.hil import dry, exit_evidence as v5


IMAGE = b"test only\0Dec 21 2026 18:37:59\0"
IDS = (11, 23, 12)


def terminal(identity, case):
    seq, prior = (9, 764) if case == "D03" else (13, 1638)
    yield f"request {identity} session=101 seq={seq} ms=60500 fence=4294967294 prior={prior} saved=2075 continuity=3 rejects=2"
    for i, (serial, start, raw) in enumerate([(4294967295, 5, 1634), (0, 15, 1638),
                                               (1, 25, 1639), (154, 1555, 1640)]):
        yield (f"read {identity} slot={i} serial={serial} ms={start},{start+1} raw={raw} "
               f"vacuum={int(i < 2)} reason=0")
    yield f"reset {identity} switch=18 handoff=0 open=28 high=1 arm=30 from=20000 rate=40000 timeout=4488"
    yield (f"settle {identity} observed=550 target=500 end=500 edges=19500,19500 reason=0 close=560 "
           "fence=54 low=1 waits=50 ticks=1000 ok=1")
    yield (f"outcome {identity} stage=9 stop=0 fault=0 interrupted_travel=0 finished=1 "
           "decision=1561 latest=154 restored=2075 retired=1")


def capture(case="D03", *, spike=False, emit=terminal):
    if case in ("C01", "C02"):
        raw = shutdown_log(list(range(1, 7)) if case == "C01" else IDS, passive=case == "C01", spike=spike)
    else:
        base, _ = peak_fixture(IDS, startup=case != "C04", sent=(3, 3), nominal=True)
        raw = app_windows(base.encode(), duration_ms=16000 if case == "C04" else 80000)
    result = []
    for line in raw.decode("ascii").splitlines():
        if not line.startswith("[Perf] "):
            result.append(line)
            continue
        body = line.split(" ", 2)[2].replace("begin v=4 ", "begin v=5 ")
        if body.startswith("begin "):
            identity = " ".join(body.split()[2:4])
            number = 0
        if body.startswith("updates "):
            count = int(case in ("C03", "D03") and identity.endswith("generation=2"))
            result.append(f"[Perf] {number} exit {identity} boot=75 count={count}")
            number += 1
            if count:
                for message in emit(identity, case):
                    result.append(f"[Perf] {number} {message}")
                    number += 1
        result.append(f"[Perf] {number} {body}")
        number += 1
    return ("\n".join(result) + "\n").encode()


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
    assert not contract.reserved_pair_image(v5.BUILD[0])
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
