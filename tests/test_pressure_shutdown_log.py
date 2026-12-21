"""Synthetic Pressure v4 streams. No live candidate is admitted."""
import hashlib

import pytest

from tests.fakes.pressure_log import diagnostic_log
from tests.fakes.pressure_shutdown import shutdown_log
from tools import hil_pilot_contract as contract, pressure_performance_log as log
from tools.qualification.hil.peaks import screen_campaign
from tools.qualification.hil.shutdown import c02_vent_spike


BUILD = contract.SHUTDOWN_REVIEW_BUILD
IDS = [11, 23, 12]


def capture(spike=True, *, passive=False):
    return shutdown_log(list(range(1, 7)) if passive else IDS, spike=spike, passive=passive)


def decode(raw, build=BUILD):
    return log.verify(raw, IDS, open_air=True, export_points=True, recorder_version=4, recorder_build=build)


def test_v4_sustained_requires_all_pulses_before_shutdown():
    from tests.fakes.pressure_log import peak_fixture
    from tests.fakes.pressure_shutdown import app_windows

    raw, _ = peak_fixture(IDS, sent=(3, 3), nominal=True)
    data = app_windows(raw.encode())

    def read(stream):
        return log.verify(stream, IDS, app_pairs=200, recorder_version=4, recorder_build=BUILD)

    result = read(data)
    full = result["sessions"][1]
    assert full["starts"] == [200, 200] and full["intervals"]["phase"]["n"] == 399
    assert sum(len(w["ending_pulses"]) for w in full["peak_windows"].values()) == 5
    # Translate the five retained peaks together, preserving all interval lengths.
    import re
    for offset in (-2000000, 6000000):
        changed = re.sub(rb"start_us=(\d+)",
                         lambda m: b"start_us=" + str((int(m[1]) + offset) % 2**32).encode(), data)
        with pytest.raises(ValueError, match="shutdown evidence"):
            read(changed)
    with pytest.raises(ValueError):
        read(data.replace(b"begin v=4", b"begin v=3", 1))
    with pytest.raises(ValueError):
        read(data.replace(b"done=400", b"done=399"))


def test_shutdown_replay_retains_exact_rejection_and_gap_across_wrap():
    raw = capture()
    with pytest.raises(log.RejectedSamples) as err:
        decode(raw)
    assert err.value.evidence["sha256"] == hashlib.sha256(raw).hexdigest()
    s, = err.value.evidence["sessions"]
    assert s["run_id"] == 12 and s["rejects"] == [1, 0]
    w = s["shutdown"]
    assert (w["image_sha256"], w["build_stamp"]) == BUILD
    assert w["first_rejection_from_open_us"] == 15000 and w["first_rejection_in_print_gap"]
    assert w["print_gap_us"] == [0, 19992]
    p, r = w["ports"]
    assert p["visits"][0]["pin_high"] is None
    assert p["visits"][3] == dict(timer_us=10000, incoming_raw=2287, previous_raw=2022,
                                   committed_raw=2022, reason="spike", pin_high=True)
    assert r["visits"][2]["committed_raw"] == 1700


@pytest.mark.parametrize("old,new", [
    (b"active=0 starts=10,10", b"active=1 starts=10,10"),
    (b"active=0 starts=10,10", b"active=0 starts=10,9"),
    (b"2287,2022", b"2323,2022"),
    (b"2287,2022", b"1700,2022"),
    (b"2287,2022,2022 reason=3 pin=2", b"2287,2022,2022 reason=3 pin=1"),
    (b"1900,2022,1900 reason=0 pin=2", b"1900,2022,1900 reason=0 pin=0"),
    (b"export 2 ms=990 n=98,98 gap_us=10000", b"export 2 ms=990 n=98,98 gap_us=15001"),
    (b"recover=0 hal=0", b"recover=1 hal=0"),
])
def test_c02_cannot_waive_other_rejections_or_active_gaps(old, new):
    raw = capture()
    assert old in raw
    with pytest.raises(log.RejectedSamples) as err:
        decode(raw.replace(old, new))
    assert c02_vent_spike(err.value.summaries, 15000) is None


def test_c02_requires_one_isolated_rejection_and_timely_visits():
    with pytest.raises(log.RejectedSamples) as err:
        decode(capture().replace(b"2287,2022", b"2322,2022"))
    sessions = err.value.summaries
    assert c02_vent_spike(sessions, 15000)["rise_raw"] == 300
    for index, counts in [(0, [1, 0]), (1, [0, 1]), (2, [2, 0]), (2, [0, 1]), (2, [1, 1])]:
        changed = sessions.copy()
        changed[index] = dict(sessions[index], rejects=counts)
        assert c02_vent_spike(changed, 15000) is None
    visits = sessions[-1]["shutdown"]["ports"][0]["visits"]
    visits[0]["timer_us"] -= 5001
    assert c02_vent_spike(sessions, 15000) is None


def test_rejection_before_window_is_preserved_without_assigning_it_to_venting():
    raw = capture().replace(b"ms=1110 timer_us=10000", b"ms=1010 timer_us=4294877296")
    raw = raw.replace(b"gap_us=0,19992", b"gap_us=4294867296,4294887288")
    raw = raw.replace(b"2287,2022,2022 reason=3", b"1950,2022,1950 reason=0")
    raw = raw.replace(b"19992 raw=1900,2022", b"20000 raw=1900,1950")
    with pytest.raises(log.RejectedSamples) as err:
        decode(raw)
    window = err.value.evidence["sessions"][0]["shutdown"]
    assert c02_vent_spike(err.value.summaries, 15000) is None
    assert window["first_rejection_from_open_us"] == -85000
    assert window["first_rejection_in_print_gap"]


def test_clean_windows_on_every_generation_and_no_legacy_downgrade():
    raw = capture(False)
    assert len(decode(raw)["sessions"]) == 3
    passive = capture(False, passive=True)
    sessions = log.verify(passive, list(range(1, 7)), recorder_version=4, recorder_build=BUILD)["sessions"]
    assert len(sessions) == 6 and all(s["shutdown"] for s in sessions)
    assert not screen_campaign(sessions)["review"]
    for version in (1, 2, 3):
        with pytest.raises(ValueError):
            log.verify(raw, IDS, recorder_version=version, open_air=True, export_points=True)
    with pytest.raises(ValueError):
        decode(diagnostic_log(IDS).encode())
    for build in (None, ("0"*64, BUILD[1]), (BUILD[0], "different")):
        with pytest.raises(ValueError, match="build"):
            decode(raw, build)


def test_inactive_pin_and_acquisition_are_not_conflated():
    raw = capture().replace(b"2287,2022,2022 reason=3 pin=2", b"0,2022,2022 reason=4 pin=0")
    raw = raw.replace(b"port=0 reason=3", b"port=0 reason=4")
    raw = raw.replace(b"2287,2022 select=0 hal=0,0", b"0,2022 select=1 hal=3,32")
    head, sep, tail = raw.rpartition(b"critical sample n=320")
    raw = head + sep.replace(b"320", b"319") + tail
    raw = raw.replace(b"1900,2022,1900 reason=0 pin=2", b"1900,2022,1900 reason=0 pin=1")
    with pytest.raises(log.RejectedSamples) as err:
        decode(raw)
    p = err.value.evidence["sessions"][0]["shutdown"]["ports"][0]["visits"]
    assert c02_vent_spike(err.value.summaries, 15000) is None
    assert p[3]["incoming_raw"] is None and p[3]["pin_high"] is None
    assert p[4]["pin_high"] is False


@pytest.mark.parametrize("old,new", [
    (b"vent id=12", b"vent id=11"), (b"visit id=12 generation=3", b"visit id=12 generation=2"),
    (b"origin_us=4293867296", b"origin_us=4294967296"), (b"end_us=500000", b"end_us=500"),
    (b"open_us=4294962296", b"open_us=100"), (b"close_us=495000,495010", b"close_us=495000,494999"),
    (b"gap_us=0,19992", b"gap_us=0,19991"), (b"gap_us=0,19992", b"gap_us=1,19993"),
    (b"slot=4", b"slot=3"), (b"port=1 slot=5", b"port=0 slot=5"), (b"slot=2 us=0", b"slot=2 us=4294957000"),
    (b"2287,2022,2022", b"2288,2022,2022"), (b"1900,2022,1900", b"1900,2021,1900"),
    (b"2287,2022,2022 reason=3", b"2287,2022,2287 reason=0"),
    (b"2022,2512,2022 reason=0 pin=2", b"2022,2512,2022 reason=0 pin=1"),
    (b"reason=3 pin=2", b"reason=3 pin=3"), (b"timer_us=10000", b"timer_us=10001"),
    (b"ms=1110 timer_us", b"ms=1113 timer_us"), (b"ms=1600 flags=0", b"ms=1600 flags=64"),
    (b"close_us=495000,495010", b"close_us=40000,495010"),
    (b"critical sample n=320", b"critical sample n=321"),
    (b"start_us=4293930296", b"start_us=4293950296"),
    (b"gap_us=0,19992", b"gap_us=4293967296,4293987288"),
    (b"CLOSED\n", b""), (b"CLOSED\n", b"extra\nCLOSED\n"),
])
def test_malformed_windows_cannot_be_used_even_for_rejection_diagnostics(old, new):
    raw = capture()
    assert old in raw
    with pytest.raises(ValueError) as err:
        decode(raw.replace(old, new))
    assert not isinstance(err.value, log.RejectedSamples)


def test_v4_requires_exclusive_qualification_pin_and_exact_build(monkeypatch):
    for key in ("C01_PARENT", "INHIBITED_PARENT", "C02_PARENT"):
        monkeypatch.setattr(contract, key, None)
    image = dict(sha256=BUILD[0], build_stamp=BUILD[1])
    assert contract.inhibited_plan(image, c01=True)["reviewed_image"]
    assert not contract.inhibited_plan(image, c01=True)["admitted"]
    for digest in (BUILD[0], contract.SHUTDOWN_PREVIEW_IMAGE, contract.RETIRED_C01_IMAGE):
        assert contract.reserved_pair_image(digest)
        assert not contract.service_image_allowed(digest) and not contract.performance_image(digest)
        assert not contract.service_image_allowed(digest, c01=True)
    monkeypatch.setattr(contract, "C01_PARENT", "1"*40)
    plan = contract.inhibited_plan(image, c01=True)
    assert plan["admitted"] and plan["recorder"] == 4 and plan["pairs"] == 0
    assert contract.service_image_allowed(BUILD[0], c01=True)
    assert contract.pressure_profile("safe-pilot", BUILD[0], production_service=True)["recorder_version"] == 4
    assert contract.pressure_profile("attended-c02", BUILD[0])["recorder_version"] == 4
    for other in (dict(image, build_stamp="Dec 21 2026 08:36:45"), dict(image, sha256=contract.SHUTDOWN_PREVIEW_IMAGE),
                  dict(sha256=contract.RETIRED_C01_IMAGE, build_stamp="Dec 21 2026 08:36:45")):
        assert not contract.inhibited_plan(other, c01=True)["reviewed_image"]
    for other in ("C02_PARENT", "INHIBITED_PARENT"):
        with monkeypatch.context() as patch:
            patch.setattr(contract, other, "2"*40)
            assert not contract.inhibited_plan(image, c01=True)["admitted"]
            assert not contract.service_image_allowed(BUILD[0], c01=True)
    monkeypatch.setattr(contract, "C01_PARENT", None)
    monkeypatch.setattr(contract, "C02_PARENT", "2"*40)
    assert contract.c02_preview(image)["admitted"]
    assert not contract.inhibited_plan(image, c01=True)["admitted"]
    assert not contract.inhibited_plan(image)["reviewed_image"]
    assert not contract.c02_preview(dict(sha256=contract.RETIRED_C01_IMAGE,
                                         build_stamp="Dec 21 2026 08:36:45"))["admitted"]
    for other in ((contract.RETIRED_C01_IMAGE, BUILD[1]), (BUILD[0], "wrong stamp")):
        monkeypatch.setattr(contract, "C02_PRIOR_BUILD", other)
        assert not contract.c02_preview(image)["admitted"]
    monkeypatch.setattr(contract, "C02_PRIOR_BUILD", BUILD)
    monkeypatch.setattr(contract, "C01_RECORDER", 3)
    assert not contract.c02_preview(image)["admitted"]


def test_unrecognized_v4_markers_are_refused():
    for marker in (b"begin v=4 id=", b"[Perf] %u vent id=", b"[Perf] %u visit id="):
        with pytest.raises(ValueError, match="offline"):
            contract.check_pressure_profile(b"pressure_session_probe trace_2104=1 " + marker, 1)
