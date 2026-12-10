import os
import sqlite3
import sys
import time
from types import SimpleNamespace
from uuid import uuid4

import pytest

from tools import attended_pressure as attended, pi_hil_session as hil, service_motion
from tools.y_threshold_search import FrameSearch, MAX_PULLS, MAX_THRESHOLD, RepeatComparison, Search, Trial, parse_gate


@pytest.mark.parametrize("failure30,failure40,candidate", [
    (None, None, 30), ("miss", None, 40), ("late", "early", 35),
    ("early", None, None), ("miss", "miss", None),
])
def test_driver1_search_screens_and_repeats_both_rates(failure30, failure40, candidate):
    search = FrameSearch()
    while pull := search.next:
        result = "clear" if pull.fixture == "free" else "hit"
        if pull.threshold == 30 and pull.fixture == "contact" and failure30:
            result = failure30
        if pull.threshold == 40 and failure40 and (pull.fixture == "free") == (failure40 == "early"):
            result = failure40
        search.record_result(pull, result, result in ("hit", "early", "late"), rate=search.rate)
    assert search.candidate == candidate
    assert len(search.history) <= MAX_PULLS
    if candidate:
        assert search.status == "qualified"
        for rate in (2000, 7589):
            assert [row["result"] for row in search.history if row["threshold"] == candidate
                    and row["rate"] == rate] == ["clear", "hit", "hit", "clear", "hit", "hit", "hit"]
    else:
        assert search.status == "no_qualified_setting"


def test_driver1_search_retains_results_at_twenty_trials():
    search = FrameSearch()
    while pull := search.next:
        result = "clear" if pull.fixture == "free" else "hit"
        if pull.threshold == 30 and pull.number == 13:
            result = "late"
        search.record_result(pull, result, result in ("hit", "late"), rate=search.rate)
    assert len(search.history) == 20 and search.status == "pull_limit" and search.candidate is None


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


def test_repeat_comparison_preserves_mixed_contact_outcomes_and_free_trips():
    campaign = RepeatComparison()
    while campaign.next:
        pull = campaign.next
        if pull.fixture == "free":
            tripped = pull.threshold == 24
            observation = "stopped_before_pad" if tripped else "free_move_completed"
        else:
            tripped = True
            observation = "skipped_at_pad" if pull.threshold == 16 and pull.number > 10 else "stopped_at_pad"
        campaign.record(pull, tripped, observation)
        with pytest.raises(ValueError):
            campaign.record(pull, tripped, observation)
    assert campaign.status == "comparison_complete"
    assert [p["fixture"] for p in campaign.history] == ["free"] * 5 + ["contact"] * 15
    for start in (0, 5, 10, 15):
        assert sorted(p["threshold"] for p in campaign.history[start:start+5]) == [16, 18, 20, 22, 24]
    assert campaign.counts()["16"] == {"free": {"clear": 1}, "contact": {"hit": 1, "late": 2}}
    assert campaign.counts()["24"] == {"free": {"early": 1}, "contact": {"hit": 3}}


@pytest.mark.parametrize("stage,mark,wrong", [("y-mark-free", "free", "pad"), ("y-mark-contact", "pad", "free")])
def test_block_gate_requires_the_named_start_mark(tmp_path, monkeypatch, capsys, stage, mark, wrong):
    session = str(uuid4())
    now = [100.]
    monkeypatch.setattr(hil, "hil_control_root", lambda: tmp_path)
    monkeypatch.setattr(hil, "hil_clock", lambda: now[0])
    monkeypatch.setattr(hil, "hil_boot_id", lambda: "boot")
    monkeypatch.setattr(sys, "stdin", SimpleNamespace(fileno=lambda: 42, isatty=lambda: True))
    monkeypatch.setitem(sys.modules, "termios", SimpleNamespace(tcflush=lambda *_: None, TCIFLUSH=0))
    monkeypatch.setattr(service_motion.select, "select", lambda readers, *_: (readers, [], []))
    replies = iter([b"Y\n", wrong.encode() + b"\n", mark.upper().encode() + b"\n"])
    monkeypatch.setattr(os, "read", lambda *_: next(replies))
    monkeypatch.setattr(time, "sleep", lambda _: now.__setitem__(0, 3001.))
    with sqlite3.connect(tmp_path / "sessions.sqlite") as db:
        db.execute("CREATE TABLE sessions(id TEXT, state TEXT, close_requested INTEGER, boot TEXT, expires REAL)")
        db.execute("INSERT INTO sessions VALUES(?, 'open', 0, 'boot', 3000)", (session,))
        db.commit()
        service_motion.open_gate(db, session, 31, stage, 120)
        nonce, = db.execute("SELECT nonce FROM motion_2019_gates").fetchone()
        for invalid in (True, wrong):
            with pytest.raises(ValueError, match="Invalid operator answer"):
                service_motion.answer_gate(db, session, 31, stage, nonce, invalid)
        service_motion.operator_console(session)
        assert service_motion.gate_receipt(db, session, stage, expected=mark)["run_id"] == 31
    assert capsys.readouterr().out.count("Please enter " + mark.upper() + " or N.") == 2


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


@pytest.mark.parametrize("fixture,answer,observation", [
    ("free", b"F\n", "free_move_completed"), ("free", b"E\n", "stopped_before_pad"),
    ("free", b"U\n", "uncertain"), ("contact", b"C\n", "stopped_at_pad"),
    ("contact", b"S\n", "skipped_at_pad"), ("contact", b"E\n", "stopped_before_pad"),
    ("contact", b"M\n", "did_not_reach_or_stall"), ("contact", b"U\n", "uncertain")])
def test_terminal_reprompts_for_wrong_fixture_on_same_observation(tmp_path, monkeypatch, capsys, fixture, answer, observation):
    session = str(uuid4())
    now = [100.]
    monkeypatch.setattr(hil, "hil_control_root", lambda: tmp_path)
    monkeypatch.setattr(hil, "hil_clock", lambda: now[0])
    monkeypatch.setattr(hil, "hil_boot_id", lambda: "boot")
    monkeypatch.setattr(sys, "stdin", SimpleNamespace(fileno=lambda: 42, isatty=lambda: True))
    monkeypatch.setitem(sys.modules, "termios", SimpleNamespace(tcflush=lambda *_: None, TCIFLUSH=0))
    monkeypatch.setattr(service_motion.select, "select", lambda readers, *_: (readers, [], []))
    wrong = b"M\n" if fixture == "free" else b"F\n"
    replies = iter([b"Y\n", wrong, answer])
    monkeypatch.setattr(os, "read", lambda *_: next(replies))
    monkeypatch.setattr(time, "sleep", lambda _: now.__setitem__(0, 3001.))
    with sqlite3.connect(tmp_path / "sessions.sqlite") as db:
        db.execute("CREATE TABLE sessions(id TEXT, state TEXT, close_requested INTEGER, boot TEXT, expires REAL)")
        db.execute("INSERT INTO sessions VALUES(?, 'open', 0, 'boot', 3000)", (session,))
        db.commit()
        stage = Trial(2, 16, fixture).gate("observe")
        service_motion.open_gate(db, session, 13, stage, 120)
        nonce, = db.execute("SELECT nonce FROM motion_2019_gates").fetchone()
        invalid = "did_not_reach_or_stall" if fixture == "free" else "free_move_completed"
        with pytest.raises(ValueError, match="Invalid operator answer"):
            service_motion.answer_gate(db, session, 13, stage, nonce, invalid)
        service_motion.operator_console(session)
        assert db.execute("SELECT run,nonce,answer FROM motion_2019_gates").fetchall() == [(13, nonce, observation)]
    prompt = capsys.readouterr().out
    choices = "F/E/U" if fixture == "free" else "C/S/E/M/U"
    assert "SGTHRS 16" in prompt and prompt.count(f"Please enter {choices}.") == 2
    assert ("F = yes, smooth full move" in prompt) == (fixture == "free")
    assert ("M = ran without reaching" in prompt) == (fixture == "contact")
