"""Offline Production recorder contract. No adapter, app or printer."""

from hashlib import sha256

import pytest

from tests.fakes.production_recorder import capture
from tools.qualification.hil.production_recorder import decode


def test_production_measurements_keep_small_margins_and_slow_responses():
    data = (capture(starts=(960, 960), trains=96)
            .replace(b"flash_n=0 flash_words=0", b"flash_n=2 flash_words=1")
            .replace(b"minimum=14000", b"minimum=2")
            .replace(b"Orch words=1500", b"Orch words=1")
            .replace(b"holds=0,0,0,0,0,0,0", b"holds=1,2,3,4,5,6,7", 1)
            .replace(b"dispatch n=1 us=3,3,3 bins=1,0,0,0,0,0",
                     b"dispatch n=1 us=900000,900000,900000 bins=0,0,0,0,0,1"))
    row = decode(data, run=23, boot=75)
    assert row["sha256"] == sha256(data).hexdigest()
    assert (row["run_id"], row["generation"], row["boot"]) == (23, 2, 75)
    assert row["stack_words"]["Orch"] == 1 and not row["missing_tasks"]
    assert (row["retired_flash_tasks"], row["flash_words"]) == (2, 1)
    assert (row["heap_bytes"], row["minimum_heap_bytes"]) == (15200, 2)
    assert row["intervals"]["phase"]["n"] == 1824 and row["peak_windows"] == {}
    assert row["intervals"]["dispatch"]["bins"][-1] == 1
    assert row["holds"] == [list(range(1, 8)), [0] * 7]
    assert row["update_mean_us"] == .125 and row["update_max_us"] == 1


def test_before_home_and_interrupted_command():
    data = capture(home=False, starts=(0, 0), sent=(1, 0), generation=3)
    row = decode(data.replace(b"\n", b"\r\n"), run=23, boot=75, generation=3)
    assert "HomeX" in row["missing_tasks"] and row["sent"] == [1, 0]
    assert row["critical_counts"]["arm"] == 0
    paused = capture(starts=(3, 2), trains=1).replace(
        b"statusGap n=11 us=3,3,3 bins=11,", b"statusGap n=8 us=3,3,3 bins=8,")
    assert decode(paused, run=23, boot=75)["starts"] == [3, 2]


@pytest.mark.parametrize("old,new,reason", [
    (b"boot=75", b"boot=76", "invalid pressure summary"),
    (b"count=0", b"count=1", "invalid pressure summary"),
    (b"generation=2", b"generation=1", "invalid pressure summary"),
    (b"id=23", b"id=24", "invalid pressure summary"),
    (b"pairs=0", b"pairs=1", "invalid pressure summary"),
    (b"flags=0", b"flags=1", "invalid pressure summary"),
    (b"stack HomeX", b"stack HomeY", "live task inventory"),
    (b"stack HomeX", b"stack Other", "Production task inventory"),
    (b"Orch words=1500", b"Orch words=5121", "memory"),
    (b"flash_n=0", b"flash_n=1", "memory"),
    (b"holds=0,", b"holds=4294967296,", "uint32"),
    (b"starts=40", b"starts=20", "start counts"),
    (b"updates n=50000", b"updates n=30000", "observer inventory"),
    (b"sent=6,6", b"sent=6,5", "status traffic"),
    (b"bins=1,0,", b"bins=0,1,", "histogram"),
    (b"us=3,3,3", b"us=3,3,4", "timing"),
])
def test_inconsistent_rows(old, new, reason):
    data = capture()
    assert old in data
    with pytest.raises(ValueError, match=reason):
        decode(data.replace(old, new, 1), run=23, boot=75)


def test_only_one_bounded_complete_export():
    data = capture()
    for bad in (data[:-1], data + data, data.split(b"[Perf] 57")[0], b"x" * 1025 + data,
                b"x" * 1048576 + data, data.replace(b"\n", b"\v", 1)):
        with pytest.raises(ValueError):
            decode(bad, run=23, boot=75)
    with pytest.raises(ValueError, match="identity"):
        decode(data, run=True, boot=75)
