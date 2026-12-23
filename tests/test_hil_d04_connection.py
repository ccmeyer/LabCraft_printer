"""Offline connection and stopped worker checks."""
from contextlib import closing
import json
import sqlite3
from time import monotonic
from types import SimpleNamespace

import pytest

from test_hil_d04_development import configured, image
from hil_water_port import WaterSerial
from tools.qualification.hil import d04_link
from tools.qualification.hil.batch import digest


@pytest.mark.parametrize("key, value", [
    ("name", "other"), ("port", "/dev/ttyUSB0"), ("baudrate", 9600), ("is_open", False),
    ("exclusive", 1), ("timeout", None), ("write_timeout", None),
])
def test_uart_contract(key, value):
    port = WaterSerial().open_fake(d04_link.PORT, 115200, timeout=.1, write_timeout=.25, exclusive=True)
    d04_link._check_port(port)
    setattr(port, key, value)
    with pytest.raises(ValueError, match="Unexpected D04 serial connection"):
        d04_link._check_port(port)


@pytest.mark.parametrize("fault", ["loaded", "crash", "busy", "reopened", "changed", "cancel",
                                    "reviewer", "withdrawn", "open"])
def test_supervised_stop(configured, image, tmp_path, qapp, monkeypatch, fault):
    from test_hil_d04_operator import Panel, active, observe
    from test_hil_d04_process import exercise_worker
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QPushButton
    from tools.qualification.hil import d04_inspection, inhibited

    # Only the Pi clock and boot are simulated. Both PIDs, IPC, Qt reader
    # shutdown, durable claim and the separate recovery dialog are real.
    monkeypatch.setattr(inhibited, "hil", SimpleNamespace(hil_boot_id=lambda: "mock-host", hil_clock=monotonic))
    probes, inspections, questions = [], [], []
    approved = fault in ("loaded", "withdrawn", "open")
    target = fault if approved else "open"

    def idle():
        probes.append(True)
        return fault != "busy" and not (fault == "reopened" and len(probes) > 1)

    class Reviewer(Panel):
        def review(self, prompt, monitor):
            questions.append(prompt["stage"])

            def respond():
                if prompt["stage"] == target:
                    active().findChildren(QPushButton)[0].click()
                else:
                    observe(active()).click()

            QTimer.singleShot(80, respond)
            return super().review(prompt, monitor)

        def inspect(self, prompt, monitor):
            inspections.append(prompt)

            def respond():
                if fault == "cancel":
                    active().findChildren(QPushButton)[0].click()
                else:
                    observe(active()).click()

            # Test the live parent heartbeat past the initial contact lease.
            QTimer.singleShot(3300 if fault == "loaded" else 80, respond)
            reply = super().inspect(prompt, monitor)
            if fault == "reviewer":
                reply["reviewer"] = "different"
            return reply

    if fault == "changed":
        real_inspect = d04_inspection.inspect

        def altered(owner, binding, result, link, confirm):
            def change(prompt):
                reply = confirm(prompt)
                with owner.conn:
                    owner.conn.execute("UPDATE d04_stop_v1 SET record='{}'")
                return reply
            return real_inspect(owner, binding, result, link, change)

        monkeypatch.setattr(d04_inspection, "inspect", altered)

    panel = Reviewer("Test operator")
    journal, row = exercise_worker(configured, image, tmp_path, fault == "crash", panel, feedback=True,
                                   port_idle=idle, inspected=approved)
    if fault == "crash":
        assert not probes and not inspections and row[2] == "claimed"
        return
    stages = ["fixture", "open", "loaded", "withdrawn"]
    assert panel.stopped and questions == stages[:stages.index(target)+1]
    report = journal["report"]
    with closing(sqlite3.connect(tmp_path / "stopped.sqlite")) as db:
        assert db.execute("SELECT receipt FROM inhibited_work_v1").fetchone() == (None,)
        clearance, = db.execute("SELECT clearance FROM hil_rack_hold_v1").fetchone()
        record = json.loads(db.execute("SELECT record FROM d04_stop_v1").fetchone()[0])
        if fault != "changed":
            assert record["writes"] == {"open": 12, "loaded": 17, "withdrawn": 48}[target]
        assert not db.execute("SELECT 1 FROM sqlite_master WHERE name='d04_transfer_v1'").fetchone()
        assert len(inspections) == int(fault != "busy")
        if approved:
            prompt, = inspections
            assert len(probes) == 2 and prompt == report["inspection"]["prompt"]
            assert (prompt["worker"], prompt["reviewer"]) == (row[1], panel.reviewer)
            assert prompt["stop_record"] == digest(record)
            assert clearance == digest(report["inspection"])
            decision, = db.execute("SELECT decision FROM hil_rack_inspection_v1").fetchone()
            assert json.loads(decision) == report["inspection"]
            with pytest.raises(ValueError):
                Panel.inspect(panel, prompt, lambda: None)
        else:
            assert clearance is None and panel.inspected == (fault != "busy")
            assert len(probes) == (2 if fault in ("reopened", "changed") else 1)
