"""First rejected conversion in numbered, offline Pressure v3 captures."""

import hashlib

import pytest

from tests.fakes.pressure_log import peak_fixture
from tools import pressure_performance_log as log
from tools.qualification.hil.peaks import screen_campaign

IDS = [11, 23, 12]
RECORD = ("reject id=23 generation=2 port=0 reason=3 ms=1510 timer_us=4294967295 "
          "raw=2240,1700 select=0 hal=0,0 active=1 starts=28,27")


def capture(*rows, rejected=True, raw=None):
    if raw is None:
        raw, _ = peak_fixture(IDS)
    output = []
    for line in raw.replace("begin v=2", "begin v=3").splitlines():
        if not line.startswith("[Perf] "):
            output.append(line)
            continue
        _, number, body = line.split(" ", 2)
        if number == "0":
            index = 0
        if rejected and body.startswith("port=0 rejects=0 starts=200"):
            body = body.replace("rejects=0", "rejects=2")
        output.append(f"[Perf] {index} {body}")
        index += 1
        if body.startswith("port=1 rejects=0 starts=200"):
            for row in rows:
                output.append(f"[Perf] {index} {row}")
                index += 1
    return ("\n".join(output) + "\n").encode()


def verify(tmp_path, data, version=3):
    path = tmp_path / "perf"
    path.write_bytes(data)
    return log.verify(path, IDS, app_pairs=200, recorder_version=version)


def test_clean_v3_requires_explicit_format(tmp_path):
    raw = capture(rejected=False)
    sessions = verify(tmp_path, raw)["sessions"]
    assert all(s["first_rejection"] is None and s["recorder_version"] == 3 for s in sessions)
    assert sessions[1]["peak_windows"]["adjacent"]["maximum_us"] == 94981
    assert not screen_campaign(sessions, app=True)["review"]
    with pytest.raises(ValueError, match="Mixed recorder"):
        screen_campaign([dict(sessions[0], recorder_version=2), *sessions[1:]], app=True)
    for old in (1, 2):
        with pytest.raises(ValueError):
            verify(tmp_path, raw, old)
    with pytest.raises(ValueError):
        verify(tmp_path, peak_fixture(IDS)[0].encode())


@pytest.mark.parametrize("reason,word,select,hal,expected", [
    (1, 40, 0, "0,0", "rail_low"), (2, 7100, 0, "0,0", "rail_high"),
    (3, 2240, 0, "0,0", "spike"), (5, 0x8678, 0, "0,0", "sensor_status"),
    (4, 0, 1, "3,32", "acquisition"), (4, 0, 0, "1,4", "acquisition"),
])
def test_rejection_always_fails_and_freezes_one_observation(tmp_path, reason, word, select, hal, expected):
    row = RECORD.replace("reason=3", f"reason={reason}").replace("2240", str(word))
    raw = capture(row.replace("select=0 hal=0,0", f"select={select} hal={hal}"))
    with pytest.raises(log.RejectedSamples) as caught:
        verify(tmp_path, raw)
    parsed = caught.value.evidence
    assert parsed["sha256"] == hashlib.sha256(raw).hexdigest()
    session, = parsed["sessions"]
    assert session["generation"] == 2 and session["run_id"] == 23 and session["rejects"] == [2, 0]
    status, error = map(int, hal.split(","))
    assert session["first_rejection"] == dict(
        port=0, reason=expected, elapsed_ms=1510, timer_us=2**32 - 1,
        incoming_raw=None if status else word, previous_raw=1700,
        operation="select" if select else "read", hal_status=status, hal_error=error,
        regulating=True, starts=[28, 27])


@pytest.mark.parametrize("old,new", [
    ("id=23", "id=11"), ("generation=2", "generation=1"), ("port=0", "port=1"),
    ("reason=3", "reason=4"), ("reason=3", "reason=5"), ("reason=3", "reason=6"),
    ("ms=1510", "ms=16001"), ("ms=1510", "ms=51"), ("4294967295", "4294967296"), ("2240", "65536"),
    ("1700", "16384"), ("2240", "1800"), ("1700", "0"), ("reason=3", "reason=1"),
    ("reason=3", "reason=2"), ("select=0", "select=1"), ("hal=0,0", "hal=0,32"),
    ("hal=0,0", "hal=3,32"), ("active=1", "active=2"),
    ("28,27", "28,29"), ("28,27", "201,200"), ("28,27", "28,26"),
])
def test_invalid_first_rejection_is_not_trusted(tmp_path, old, new):
    with pytest.raises(ValueError) as err:
        verify(tmp_path, capture(RECORD.replace(old, new)))
    assert not isinstance(err.value, log.RejectedSamples)


def test_incomplete_extra_or_unbound_lines_cannot_supply_diagnostics(tmp_path):
    for raw in (capture(), capture(RECORD, RECORD), capture(RECORD, rejected=False),
                capture(RECORD).replace(b"CLOSED", b""), capture(RECORD).replace(b"peak 4 ", b"peak 5 ")):
        with pytest.raises(ValueError) as err:
            verify(tmp_path, raw)
        assert not isinstance(err.value, log.RejectedSamples)
