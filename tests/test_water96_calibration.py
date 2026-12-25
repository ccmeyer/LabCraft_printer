"""Exercise the Water96 imager through the isolated calibration controls."""
from hashlib import sha256
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QObject, QEvent, Signal
from PySide6.QtWidgets import QDialog

from CalibrationClasses.CharacterizationResults import (
    CharacterizationSummaryProxyModel, CharacterizationSummaryTableModel, _summary_row_fingerprint,
)
from CalibrationStorageContracts import materialize_characterization_rows
from rack_transfer_helpers import rack_app
from tools.qualification.hil.water96_calibration import (
    _capture_sweep, _fresh_row, _save_image, calibrate_head, verify_saved,
)
from tools.qualification.hil.water96_design import install_water96
from tools.qualification.hil.water96_pickup import HeadAssignment, _Pickup
from tools.virtual_workflows.page_drivers import RackDriver


class ImagerSession(_Pickup):
    """Isolate the calibration controls from the rest of the attended transfer."""
    def eventFilter(self, widget, event):
        if event.type() == QEvent.Show and isinstance(widget, QDialog):
            if not self.calibration_dialog or not self.calibration_dialog(widget):
                self.problem = widget.windowTitle()
                widget.reject()
        return False

    def move_to(self, name):
        assert name == "camera"
        self.view.coordinates_box.location_buttons[name].click()
        yield from self.wait(self.idle, "camera")


@pytest.mark.sil_lifecycle
def test_calibrate_held_head(rack_app, qtbot):
    context, controls, errors = rack_app
    view = context.view
    view.show_well_plate_tab()
    setup = install_water96(view)
    setup.click()
    qtbot.waitUntil(lambda: setup.text() == "Water96 loaded")
    rack = RackDriver(context)
    rack.set_slot_volume(0, 200)
    rack.confirm_and_load(0)

    owner = ImagerSession(context.app, context, setup, lambda: False, None)
    owner.calibrating = owner.calibration = True
    owner.slot = owner.rack.slots[0]
    owner.head = owner.rack.gripper_printer_head
    original = owner.plan = owner.original_plan = owner.experiment.get_execution_plan_snapshot()
    owner.assignment = HeadAssignment(original.plan_id, original.stocks[0].stock_id,
                                      owner.head.printer_head_id, slot=1, volume_ul=200)
    owner.epoch = owner.model.get_motion_trust_epoch()
    seen = []
    view.pressure_box.calibrate_pressure_button.pressed.connect(lambda: seen.append("open"))
    steps = calibrate_head(owner)
    try:
        for _ in range(150):
            try:
                next(steps)
            except StopIteration as stop:
                result = stop.value
                break
            qtbot.wait(40)
        else:
            pytest.fail(f"Calibration stalled. {owner.problem} {errors}")
    finally:
        steps.close()
        context.app.removeEventFilter(owner)
    assert not errors and seen == ["open"]
    assert result["simulated"] and not result["image_sha256"]
    assert owner.plan.plan_id == original.plan_id and owner.plan is not original
    assert not owner.model.regulating_print_pressure and not owner.model.regulating_refuel_pressure
    directory = owner.experiment.experiment_dir_path
    measured = verify_saved(directory, original.plan_id, owner.assignment.head_id, 200)
    assert dict(measured, simulated=True, image_sha256=None) == result
    assert measured["drops_per_well"] == round(90 / measured["effective_nl"])
    with pytest.raises(ValueError, match="head"):
        verify_saved(directory, original.plan_id, "unexpected", 200)
    with pytest.raises(ValueError, match="fixture volume"):
        verify_saved(directory, original.plan_id, owner.assignment.head_id, 1)


def test_characterization_evidence_is_fresh_and_matches_pressure(qapp, tmp_path, monkeypatch):
    import cv2
    import numpy as np

    class Manager(QObject):
        captureCompleted = Signal()

    manager = Manager()
    manager._run_id = "current"
    image = np.arange(64, dtype=np.uint8).reshape(8, 8)
    process = manager.activeCalibration = SimpleNamespace(
        phase_name="pressure_sweep_characterization", cur_pressure=0.6, droplet_image=image.copy(),
        state_capture=SimpleNamespace(active=lambda: True))
    frames = {}
    manager.captureCompleted.connect(lambda: _capture_sweep(manager, frames))
    manager.captureCompleted.emit()
    process.state_capture.active = lambda: False
    process.cur_pressure = 0.7
    manager.captureCompleted.emit()
    process.state_capture.active = lambda: True
    process.cur_pressure = 0.8
    process.droplet_image.fill(0)
    manager.captureCompleted.emit()

    model = CharacterizationSummaryTableModel()
    proxy = CharacterizationSummaryProxyModel()
    proxy.setSourceModel(model)
    dialog = SimpleNamespace(
        summary_table_proxy_model=proxy, summary_table_model=model,
        _summary_row_fingerprint=_summary_row_fingerprint,
        _validate_selected_characterization_candidate=lambda row, require_idle: {"ok": require_idle},
    )
    selected, = materialize_characterization_rows(
        {"phase": process.phase_name, "settings": {"print_width": 1300},
         "result": {"pressures": [{"pressure": 0.6, "mean_volume": 10.0,
                                   "valid": True, "cv_volume_percent": 1.0}]}},
        {"source_run_id": manager._run_id},
    )
    selected["run_id"] = selected["source_run_id"]
    manager._run_id = None
    run_id, = {run for run, pressure in frames}
    invalid = [dict(selected, run_id="another"), dict(selected, synthetic=True),
               dict(selected, valid=False), dict(selected, row_state="in_progress"),
               dict(selected, printing_mode="stream")]
    model.set_rows(invalid)
    with pytest.raises(ValueError, match="No fresh"):
        _fresh_row(dialog, set(), False, run_id)
    rejected = dict(selected, valid=False, invalid_reason="no droplet")
    model.set_rows([rejected])
    one_frame = {(run_id, 0.6): image}
    assert _fresh_row(dialog, set(), False, run_id, frames=one_frame) == {
        "run_id": run_id, "invalid": [{"pressure_psi": 0.6, "invalid_reason": "no droplet"}]}
    for change in ({"synthetic": True}, {"run_id": "other"}, {"pressure_psi": 0.7},
                   {"row_state": "in_progress"}, {"invalid_reason": None}, {"invalid_reason": " "},
                   {"invalid_reason": 2}):
        model.set_rows([dict(rejected, **change)])
        with pytest.raises(ValueError, match="No fresh"):
            _fresh_row(dialog, set(), False, run_id, frames=one_frame)
    for extra in (rejected, dict(rejected, run_id="other"), dict(rejected, phase="recheck")):
        model.set_rows([rejected, extra])
        with pytest.raises(ValueError, match="No fresh"):
            _fresh_row(dialog, set(), False, run_id, frames=one_frame)
    for run, pressure in ((" ", 0.6), (12, 0.6), (run_id, 0), (run_id, True),
                          (run_id, float("inf")), (run_id, "0.6")):
        model.set_rows([dict(rejected, run_id=run, pressure_psi=pressure)])
        with pytest.raises(ValueError, match="No fresh"):
            _fresh_row(dialog, set(), False, run, frames={(run, pressure): image})
    model.set_rows([rejected])
    with pytest.raises(ValueError, match="No fresh"):
        _fresh_row(dialog, {_summary_row_fingerprint(rejected)}, False, run_id, frames=one_frame)
    model.set_rows([selected])
    with pytest.raises(ValueError, match="No fresh"):
        _fresh_row(dialog, {_summary_row_fingerprint(selected)}, False, run_id)
    model.set_rows([dict(selected, pressure_psi=0.8, mean_nL=9.9), selected])
    _, row = _fresh_row(dialog, set(), False, run_id)
    assert row["pressure_psi"] == 0.6
    monkeypatch.setenv("LABCRAFT_DEVELOPMENT_HARDWARE_AUTHORIZATION", str(tmp_path / "authorization.json"))
    with pytest.raises(ValueError, match="No droplet image"):
        _save_image(frames, dict(row, pressure_psi=0.7))
    digest = _save_image(frames, row)
    raw = (tmp_path / "droplet.png").read_bytes()
    assert digest == sha256(raw).hexdigest()
    np.testing.assert_array_equal(cv2.imdecode(np.frombuffer(raw, dtype=np.uint8), cv2.IMREAD_UNCHANGED), image)
    with pytest.raises(FileExistsError):
        _save_image(frames, row)
