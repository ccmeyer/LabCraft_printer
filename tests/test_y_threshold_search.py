import os
import sqlite3
import time
from uuid import uuid4

import pytest

from tools import attended_pressure as attended, pi_hil_session as hil, service_motion
from tools.y_threshold_search import MAX_PULLS, MAX_THRESHOLD, Search, Trial, parse_gate


@pytest.mark.parametrize("boundary", range(1, MAX_THRESHOLD + 1))
def test_finds_lowest_repeatable_threshold_with_controls(boundary):
    search = Search()
    while search.next:
        pull = search.next
        assert parse_gate(pull.gate("ready")) == pull
        assert parse_gate(pull.gate("observe")) == pull
        trip = pull.fixture == "contact" and pull.threshold >= boundary
        observed = "free_move_completed" if pull.fixture == "free" else "stopped_at_pad" if trip else "skipped_at_pad"
        search.record(pull, trip, observed)
    assert search.status == "qualified" and search.candidate == boundary
    assert len(search.history) <= MAX_PULLS
    assert [p["result"] for p in search.history[-10:]] == ["clear", "hit"] * 5


@pytest.mark.parametrize("damage,expected", [("early", "no_separation"), ("miss", "no_separation"),
                                            ("late", "no_separation"), ("uncertain", "inconclusive")])
def test_does_not_invent_a_threshold(damage, expected):
    search = Search()
    while search.next:
        trip = damage in ("early", "late")
        observation = {"early": "stopped_before_pad", "miss": "skipped_at_pad",
                       "late": "skipped_at_pad", "uncertain": "uncertain"}[damage]
        search.record(search.next, trip, observation)
    assert search.status == expected and search.candidate is None


def test_cannot_replay_a_pull_or_turn_an_uncertain_start_into_a_second_permit(tmp_path, monkeypatch):
    monkeypatch.setattr(hil, "hil_boot_id", lambda: "test-boot")
    monkeypatch.setattr(hil, "hil_clock", time.monotonic)
    monkeypatch.setattr(attended.os, "getppid", os.getpid)
    session = str(uuid4())
    grant = {"restore_on_close": True, "candidates": [], "max_attempts": 0}
    with hil.PiHilSession.open(tmp_path, session, grant, boot="test-boot", clock=time.monotonic,
            duration=1200, reserve=600, recovery_binding={"release": ["r", "s"]}) as owner:
        def confirm(stage, run, answer):
            service_motion.open_gate(owner.conn, session, run, stage, 120)
            nonce, = owner.conn.execute("SELECT nonce FROM motion_2019_gates WHERE session=? AND stage=?",
                                        (session, stage)).fetchone()
            service_motion.answer_gate(owner.conn, session, run, stage, nonce, answer)

        def issue(pull, run):
            return attended.issue(owner, "image", 7, run, socket6_y=True, search_trial=pull)

        first, second = Trial(1, 24, "contact"), Trial(2, 16, "contact")
        confirm(first.gate("ready"), 70, True)
        token = issue(first, 70)
        scope = attended.Socket6YSearchSession(owner.conn, session, token)
        assert scope.selector == first.selector
        scope.start(len, b"probe", 71, "SAFE")
        scope.probe_run = 71
        scope.start(len, b"pull", 72, "FULL")
        with pytest.raises(sqlite3.IntegrityError):
            issue(first, 70)
        with pytest.raises(ValueError):
            scope.start(len, b"replay", 73, "FULL")
        confirm(second.gate("ready"), 72, True)
        with pytest.raises(ValueError):
            issue(second, 72)
        confirm(first.gate("observe"), 72, "stopped_at_pad")
        assert issue(second, 72) != token
        assert not scope.allowed()
