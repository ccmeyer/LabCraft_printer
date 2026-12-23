"""The real observation dialog with test-only clicks and a simulated serial peer."""

import json

import pytest
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QCheckBox, QPushButton

from test_hil_d04_development import configured
from test_hil_d04_process import exercise_worker
from test_hil_d04_qualification import image
from tools.qualification.hil import d04_confirmations, d04_development, d04_fixture
from tools.qualification.hil.d04_operator import Panel


def active():
    dialog = QApplication.activeModalWidget()
    if dialog and dialog.objectName() == "waterReview":
        return dialog


def observe(dialog):
    boxes = dialog.findChildren(QCheckBox)
    cancel, proceed = dialog.findChildren(QPushButton)
    assert cancel.isDefault() and not proceed.isDefault() and not proceed.isEnabled()
    assert boxes and not any(box.isChecked() for box in boxes)
    for box in boxes:
        assert not proceed.isEnabled()
        box.click()
    assert proceed.isEnabled()
    return proceed


def test_reviewed_route(configured, image, tmp_path, qapp):
    class Reviewer(Panel):
        def review(self, prompt, monitor):
            # Stay longer than the three-second contact lease during the loaded handoff.
            delay = 3400 if prompt["stage"] == "loaded" else 150
            QTimer.singleShot(delay, lambda: observe(active()).click())
            return super().review(prompt, monitor)
    panel = Reviewer("Test operator")
    journal, _ = exercise_worker(configured, image, tmp_path, False, panel)
    assert journal["state"] == "closed" and panel.index == 4 and not panel.stopped
    recording = json.loads((tmp_path / "attended.json").read_bytes())
    assert recording["grant"]["reviewer"] == "Test operator"
    assert recording["grant"]["operator"] == "simulated"
    assert not recording["report"]["physical_qualification"]


def test_live_setup_times_out_before_installation(qapp, monkeypatch):
    from tools.qualification.hil import d04_operator
    request = dict(operator="Test operator", windows_transaction_id="fixture-session")
    panel = Panel(request["operator"])
    panel.operator = panel.reviewer
    now = [0]
    monkeypatch.setattr(d04_operator, "monotonic", lambda: now[0])
    ticks = []

    def monitor():
        if active():
            now[0] += 60
            ticks.append(now[0])

    assert d04_confirmations.review_setup(request, panel, monitor) is None
    assert ticks == [60, 120] and panel.stopped and not panel.index


def test_setup_is_bound_to_physical_assignment_and_request():
    request = dict(operator="Test operator", windows_transaction_id="one")
    class Reviewer:
        def review(self, question, monitor):
            return d04_confirmations._expected(question)
    setup = d04_confirmations.review_setup(request, Reviewer(), lambda: None)
    fixture = prompt()["fixture"]
    grant = dict(request=request, session="one", reviewer=request["operator"], development=fixture, setup=setup)
    assert d04_confirmations.verify_setup(grant)["stage"] == "fixture"
    for changed in (dict(session="two"), dict(request=dict(request, operator="different")),
                    dict(setup=dict(setup, nonce="different")), dict(development=dict(fixture, head="other")),
                    dict(development=dict(fixture, water=dict(fixture["water"], load_ul=100)))):
        with pytest.raises(ValueError):
            d04_confirmations.verify_setup(dict(grant, **changed))


def prompt():
    fixture = dict(head=d04_fixture.SLOT_HEAD, water=dict(load_ul=200, drop_nl=10, basis=d04_fixture.PHASE))
    return d04_confirmations.prompt_for(dict(session="session-1", operator="simulated",
        reviewer="Test operator", development=fixture), "fixture", "one-shot")


@pytest.mark.parametrize("fault", ["stop", "closed", "lost", "time", "changed", "no-checks"])
def test_dialog_failures(qapp, monkeypatch, fault):
    from tools.qualification.hil import d04_operator
    p = prompt()
    panel = Panel(p["reviewer"])
    now = [1.]
    monkeypatch.setattr(d04_operator, "monotonic", lambda: now[0])
    calls = []

    def monitor():
        if calls and fault == "lost":
            raise ValueError("Lost link")
        calls.append(True)
        if len(calls) == 2 and fault == "time":
            now[0] += 30

    def act():
        dialog = active()
        if fault == "stop":
            dialog.findChildren(QPushButton)[0].click()
        elif fault == "closed":
            dialog.close()
        elif fault == "changed":
            p["nonce"] = "other"
            observe(dialog).click()
        elif fault == "no-checks":
            dialog.accept()

    QTimer.singleShot(20, act)
    if fault in ("stop", "closed"):
        assert panel.review(p, monitor) is None
    else:
        with pytest.raises(ValueError):
            panel.review(p, monitor)
    with pytest.raises(ValueError, match="stopped"):
        panel.review(prompt(), monitor)


@pytest.mark.parametrize("field", ["operator", "reviewer", "stage", "checks", "load_ul", "drop_nl", "basis"])
def test_unbound_prompt_refused(qapp, field):
    p = prompt()
    if field in p:
        p[field] = "different"
    else:
        p["fixture"]["water"][field] = "different"
    with pytest.raises(ValueError, match="Unexpected"):
        Panel("Test operator").review(p, lambda: pytest.fail("Displayed an unbound decision"))


def test_local_record_only(configured, tmp_path, qapp):
    folder = tmp_path / "offline"
    folder.mkdir()
    with d04_development.bootstrap(configured, folder, serial_factory=lambda *a: pytest.fail("open")) as app:
        head = d04_fixture.build(app)
        with pytest.raises(ValueError, match="fresh"):
            d04_fixture.build(app)
        app.model.rack_model.confirm_slot(0)
        for volume in (None, 20, float("nan"), -200):
            head.current_volume = volume
            with pytest.raises(ValueError, match="Water load"):
                app.identity()
        head.set_absolute_volume(200.)
        identity = app.identity()
        records = json.loads((folder / "experiments/d04/execution_calibrations.json").read_bytes())
        row, = records["records"].values()
        assert identity["water"]["load_ul"] == 200 and row["effective_volume_nL"] == 10
        assert row["record_id"] == identity["calibration"] and row["phase"] == d04_fixture.PHASE
        assert row["measured_volume_nL"] is row["result_id"] is row["run_id"] is None
        assert row["pressure_psi"] == .6 and row["pw_us"] == 1300
        assert not app.board.ser and not app.board.reader
        head.target_droplet_volume = 12
        with pytest.raises(ValueError, match="Water record"):
            app.identity()


def test_review_stop_after_pickup(configured, image, tmp_path, qapp):
    class StopLoaded(Panel):
        def review(self, prompt, monitor):
            if prompt["stage"] == "loaded":
                QTimer.singleShot(200, lambda: active().reject())
            else:
                QTimer.singleShot(100, lambda: observe(active()).click())
            return super().review(prompt, monitor)
    panel = StopLoaded("Test operator")
    journal, _ = exercise_worker(configured, image, tmp_path, False, panel, expect_stop=True)
    assert panel.stopped and panel.index == 2
    assert journal["state"] == "recovery-required" and "service" not in journal["report"]
    assert "Operator stopped" in journal["report"]["stop"]


@pytest.mark.parametrize("name", ["", "   ", "simulated", "A\nB"])
def test_unnamed_reviews_refused(name):
    with pytest.raises(ValueError):
        Panel(name)
