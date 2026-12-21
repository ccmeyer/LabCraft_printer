"""Synthetic Pressure v4 streams. No live candidate is admitted."""
import hashlib
import re

import pytest

from tests.fakes.pressure_log import diagnostic_log
from tools import hil_pilot_contract as contract, pressure_performance_log as log
from tools.qualification.hil.peaks import screen_campaign


BUILD = contract.SHUTDOWN_REVIEW_BUILD
IDS = [11, 23, 12]
ORIGIN = 2**32 - 1100000  # The first post-open print stamp is exactly zero.


def window(identity, spike):
    gap = "0,19992" if spike else f"{ORIGIN},{ORIGIN+10000}"
    yield (f"vent {identity} origin_us={ORIGIN} end_us=500000 open_us=4294962296,4294962306 "
           f"close_us=495000,495010 gap_us={gap}")
    for port in range(2):
        values = ([2075, 2075, 1700, 1640, 1640, 1640] if port else
                  [2512, 2512, 2022, 2287 if spike else 1950, 1900, 1710])
        previous = values[0]
        for slot, word in enumerate(values):
            time = (slot-2)*10000 + 4000*port
            if spike and not port and slot == 4:
                time -= 8
            reason = 3 if spike and port == 0 and slot == 3 else 0
            committed = previous if reason else word
            yield (f"visit {identity} port={port} slot={slot} us={time % 2**32} "
                   f"raw={word},{previous},{committed} reason={reason} pin={2 if slot >= 2 else 0}")
            previous = committed


def capture(spike=True, *, passive=False):
    raw = diagnostic_log(IDS if not passive else list(range(1, 7)), passive=passive)
    rows = []
    for line in raw.splitlines():
        if not line.startswith("[Perf] "):
            rows.append(line)
            continue
        _, _, body = line.split(" ", 2)
        if body.startswith("begin "):
            identity = " ".join(body.split()[2:4])
            body = f"begin v=4 {identity} ms=1600 flags=0"
            failed = spike and identity == "id=12 generation=3"
            number = 0
        if body.startswith(("freshP ", "freshR ")):
            body = body.split()[0]
            if failed and body == "freshP":
                body += " n=158 us=10000,10063,19992 bins=0,0,156,2,0,0"
            else:
                body += " n=159 us=10000,10000,10000 bins=0,0,159,0,0,0"
        if body.startswith("critical sample "):
            body = "critical sample n=320 us=4,4,6"
        if body.startswith("export "):
            ms = [800, 900, 990][int(body.split()[1])]
            n = ms // 10 - 1
            body = re.sub(r"ms=\d+ n=\d+,\d+ gap_us=3,3", f"ms={ms} n={n},{n} gap_us=10000,10000", body)
        if body.startswith("peak "):
            body = re.sub(r"start_us=(\d+)", lambda m: f"start_us={ORIGIN+50000+int(m[1])}", body)
        if failed and body.startswith("port=0 "):
            body = body.replace("rejects=0", "rejects=1")
        if body.startswith("updates "):
            for entry in window(identity, failed):
                rows.append(f"[Perf] {number} {entry}")
                number += 1
        rows.append(f"[Perf] {number} {body}")
        number += 1
        if failed and body.startswith("port=1 "):
            rows.append(f"[Perf] {number} reject {identity} port=0 reason=3 ms=1110 timer_us=10000 "
                        "raw=2287,2022 select=0 hal=0,0 active=0 starts=10,10")
            number += 1
    return ("\n".join(rows) + "\n").encode()


def decode(raw, build=BUILD):
    return log.verify(raw, IDS, open_air=True, export_points=True, recorder_version=4, recorder_build=build)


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


def test_rejection_before_window_is_preserved_without_assigning_it_to_venting():
    raw = capture().replace(b"ms=1110 timer_us=10000", b"ms=1010 timer_us=4294877296")
    raw = raw.replace(b"gap_us=0,19992", b"gap_us=4294867296,4294887288")
    raw = raw.replace(b"2287,2022,2022 reason=3", b"1950,2022,1950 reason=0")
    raw = raw.replace(b"19992 raw=1900,2022", b"20000 raw=1900,1950")
    with pytest.raises(log.RejectedSamples) as err:
        decode(raw)
    window = err.value.evidence["sessions"][0]["shutdown"]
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


def test_shutdown_images_are_offline_only():
    for digest in (BUILD[0], contract.SHUTDOWN_PREVIEW_IMAGE):
        assert contract.reserved_pair_image(digest)
        assert not contract.service_image_allowed(digest) and not contract.performance_image(digest)
        assert "offline" in contract.reserved_message(digest)
        candidate = dict(sha256=digest, build_stamp=BUILD[1])
        for plan in (contract.inhibited_plan(candidate), contract.inhibited_plan(candidate, c01=True),
                     contract.c02_preview(candidate)):
            assert not plan["reviewed_image"] and not plan["admitted"]
    for marker in (b"begin v=4 id=", b"[Perf] %u vent id=", b"[Perf] %u visit id="):
        with pytest.raises(ValueError, match="offline"):
            contract.check_pressure_profile(b"pressure_session_probe trace_2104=1 " + marker, 1)
