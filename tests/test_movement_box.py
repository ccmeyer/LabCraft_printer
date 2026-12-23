from types import SimpleNamespace

from PySide6.QtCore import QObject, QPointF, Signal
from PySide6.QtGui import QColor

from View import MovementBox


class _Model(QObject):
    machine_state_updated = Signal()


def test_movement_marker_follows_latest_machine_position(qtbot):
    model = _Model()
    window = SimpleNamespace(color_dict={"dark_gray": QColor("gray")})
    box = MovementBox(window, model, controller=None)
    qtbot.addWidget(box)

    for x, y, z in [(0, 0, 0), (150, 60, 25)]:
        model.machine_model = SimpleNamespace(current_x=x, current_y=y, current_z=z)
        model.machine_state_updated.emit()
        assert box.xy_position_series.points() == [QPointF(y, x)]
        assert box.z_position_series.points() == [QPointF(0, -z)]
