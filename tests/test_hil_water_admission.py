"""No Pi, privileged process, UART or device access."""
from contextlib import closing
import json
import os
import sqlite3
from types import SimpleNamespace

import pytest

from tools import hil_pilot_contract as contract, lc001_bench as helper, pi_hil_session as hil
from tools.qualification.hil import inhibited


@pytest.mark.parametrize("case", [None, "boot", "reboot", "modified", "revoked", "later", "absent"])
def test_final_d03_required_before_water(monkeypatch, case):
    report = dict(attended_d03=dict(parent=dict(pi_boot="boot")))
    monkeypatch.setattr(contract, "D04_PRIOR", dict(session="d03", grant="grant", report=hil.hil_digest(report)))
    with closing(sqlite3.connect(":memory:")) as db:
        db.execute("CREATE TABLE sessions(id,binding,boot,state,close_requested,report)")
        if case == "modified":
            report["status"] = "passed"
        if case != "absent":
            db.execute("INSERT INTO sessions VALUES ('d03','grant',?,'closed',?,?)",
                       ("other" if case == "reboot" else "boot", int(case == "revoked"), json.dumps(report)))
        if case == "later":
            db.execute("INSERT INTO sessions VALUES ('other','grant','boot','closed',0,'{}')")
        db.execute("PRAGMA query_only=ON")
        if case:
            with pytest.raises(ValueError, match="D03"):
                contract.water_predecessor(db, "other" if case in ("boot", "reboot") else "boot")
        else:
            assert contract.water_predecessor(db, "boot") == hil.hil_digest(report)


@pytest.mark.parametrize("fault", [
    None, "binding", "boot", "state", "close_requested", "report", "recovery", "missing", "attendance",
    "requests", "dfu_permits", "lc001_readbacks", "lc001_watchdog_v1", "inhibited_work_v1",
    "hil_rack_hold_v1", "hil_rack_inspection_v1", "other", "between", "later", "changed-d03", "no-d03",
])
def test_water_refusal_is_read_only_and_exact(monkeypatch, fault):
    d03 = dict(attended_d03=dict(parent=dict(pi_boot="boot")))
    refusal = dict(status="failed", stages=[])
    monkeypatch.setattr(contract, "D04_PRIOR", dict(session="dry", grant="dry-key", report=hil.hil_digest(d03)))
    monkeypatch.setattr(contract, "D04_REFUSAL", dict(session="spent", grant="key", boot="boot",
                                                     recovery="release", report=hil.hil_digest(refusal)))
    with closing(sqlite3.connect(":memory:")) as db:
        db.execute("CREATE TABLE sessions(id,binding,boot,state,close_requested,report,recovery)")
        def add(key, grant, report, state="closed"):
            db.execute("INSERT INTO sessions VALUES (?,?, 'boot',?,0,?,'release')",
                       (key, grant, state, json.dumps(report)))

        if fault != "no-d03":
            add("dry", "dry-key", {} if fault == "changed-d03" else d03)
        if fault == "between":
            add("intervening", "other", {})
        add("other" if fault == "other" else "spent", "key", refusal)
        if fault == "later":
            add("later", "key", refusal)
        if fault in ("binding", "boot", "state", "close_requested", "report", "recovery"):
            db.execute(f"UPDATE sessions SET {fault}='0' WHERE id='spent'")
        for table in ("requests", "dfu_permits", "lc001_readbacks", "lc001_watchdog_v1",
                      "inhibited_work_v1", "inhibited_contact_v1", "hil_rack_hold_v1", "hil_rack_inspection_v1"):
            if fault == "missing" and table == "dfu_permits":
                continue
            db.execute(f"CREATE TABLE {table}(session)")
            if fault == table or (table == "inhibited_contact_v1" and fault != "attendance"):
                db.execute(f"INSERT INTO {table} VALUES ('spent')")
            db.execute(f"INSERT INTO {table} VALUES ('dry')")

        db.execute("PRAGMA query_only=ON")
        if fault:
            with pytest.raises(ValueError):
                contract.water_predecessor(db, "boot")
        else:
            assert contract.water_predecessor(db, "boot") == contract.D04_PRIOR["report"]

        db.execute("PRAGMA query_only=OFF")
        add("new", "fresh", {}, state="open")
        db.execute("PRAGMA query_only=ON")
        if fault:
            from tools.qualification.hil import app_qualification
            with pytest.raises(ValueError):
                app_qualification.check_predecessor_report(
                    db, "new", "boot", dict(profile="d04", prior=contract.D04_PRIOR), contract.EXIT_REVIEW_BUILD)
        else:
            assert contract.water_prior_row(db, "boot", "new")[0] == "dry"
            with pytest.raises(ValueError):  # An open session blocks a new lock trial.
                contract.water_predecessor(db, "boot")


@pytest.mark.parametrize("case", ["closed", "old", "unused", "incomplete", "different", "clear",
                                  "held", "lost", "unrelated", "stale", "uncertain", "missing"])
def test_release_guard(tmp_path, case):
    db = tmp_path / "sessions.sqlite"
    if case != "missing":
        with closing(sqlite3.connect(db)) as conn, conn:
            conn.execute("CREATE TABLE sessions(id TEXT, state TEXT)")
            conn.execute("CREATE TABLE requests(session TEXT, kind TEXT, state TEXT)")
            state = dict(closed="closed", old="reconciled", unused="open", held="closed",
                         lost="recovery-required", incomplete="open").get(case, "closing")
            conn.execute("INSERT INTO sessions VALUES ('owner',?)", (state,))
            if case != "unused":
                conn.execute("INSERT INTO requests VALUES ('owner','restore',?)",
                             ("started" if case == "uncertain" else "complete",))
            if case not in ("old", "unused", "incomplete"):
                conn.execute("CREATE TABLE hil_rack_hold_v1(session TEXT, clearance TEXT)")
                conn.execute("INSERT INTO hil_rack_hold_v1 VALUES ('owner',?)",
                             (None if case in ("held", "lost") else "a"*64,))
                if case == "unrelated":
                    conn.execute("INSERT INTO hil_rack_hold_v1 VALUES ('other',NULL)")
    def check():
        hil.hil_require_bench_release(db, "other" if case == "different" else "owner",
                                      "other" if case == "stale" else "owner")
    if case in ("closed", "old", "unused", "clear"):
        check()
    else:
        with pytest.raises((hil.HilMachineBusy, sqlite3.OperationalError)):
            check()
    assert db.exists() == (case != "missing")


def test_helper_checks_release_after_dropping_privilege(monkeypatch):
    def run(*args, **kwargs):
        assert list(args[:len(helper.credentials(True))]) == helper.credentials(True)
        source, reservation = args[-2:]
        assert reservation == "lease" and "hil_require_bench_release(db," in source
        compile(source, "<release>", "exec")
        return SimpleNamespace(stdout="ok")
    monkeypatch.setattr(helper, "call", run)
    assert helper.release_proof("lease") == "ok"


@pytest.mark.parametrize("case", ["refresh", "future", "expired", "deadline", "revoked", "lost"])
def test_worker_refresh_between_permission_and_contact(monkeypatch, case):
    # The owner can renew contact after the first query and before the second.
    clock = SimpleNamespace(now=100.)
    monkeypatch.setattr(inhibited, "hil", SimpleNamespace(hil_clock=lambda: clock.now, hil_boot_id=lambda: "boot"))
    permit = inhibited.ServicePermit.__new__(inhibited.ServicePermit)
    permit.binding = dict(pi_boot="boot", approval="grant")
    permit.session = "id"
    permit.key = ("id", "token", os.getppid(), os.getpid())

    class DB:
        def execute(self, sql, args):
            if "inhibited_work_v1" in sql:
                return SimpleNamespace(fetchone=lambda: (100.01 if case == "deadline" else 101.,
                                                          json.dumps(permit.binding)))
            assert "inhibited_contact_v1" in sql
            clock.now = 100.02
            contact = dict(future=100.03, expired=97.02, lost=None).get(case, 100.01)
            return SimpleNamespace(fetchone=lambda: ("grant", "boot", "open", int(case == "revoked"),
                                                      2000., contact))
    permit.db = DB()
    if case == "refresh":
        permit.check()
    else:
        with pytest.raises(ValueError):
            permit.check()
