"""
Explicit M9B.3 candidate overlay. Requires the reliability task's app_plate fixture
and the companion hil_6f_receipts module. See docs/hil_6f_verification.md.
"""

import struct

import pytest

import Machine_FreeRTOS as mfr
from test_dispense_operator_workflow import app_plate, _idle_frame, machine
from test_execution_dispense_recovery import _open
from hil_6f_receipts import ack, receipt, snapshot
from test_recovery_reader_boundaries import SIX, _status, _delivery, _tlv, _frame


@pytest.mark.parametrize("point", ["before_bye", "between"])
@pytest.mark.parametrize("kind", ["six", "invalid", "overrun", "tag_only", "bad_length"])
def test_button_reconnect(qtbot, app_plate, point, kind):
    trial, ctrl, window, button, ports = app_plate
    board = trial.board
    caps = board._transport_capabilities
    held = snapshot(trial.em)
    assert len(_status(SIX, 0)) == 191
    normal = _status(SIX, 1)
    assert len(normal) == 205 and normal[-24:-2] == receipt(trial.seq, "six")
    late = _frame(normal[2:-24] + receipt(trial.seq, kind))

    def inject():
        count = board.reader.receive_snapshot()["processed_count"]
        ports[0].append_inbound(late)
        qtbot.waitUntil(lambda: board.reader.receive_snapshot()["processed_count"] == count + 1)
        assert not board.reader.receive_snapshot()["crc_errors"]
        assert not trial.em.get_execution_resume_eligibility().get("review_dispense")

    if point == "before_bye":
        inject()
    button.click()
    bye = board._goodbye_seq32
    assert ports[0].writes[-1][2] == mfr.GOODBYE
    count = board.reader.receive_snapshot()["processed_count"]
    ports[0].append_inbound(ack(mfr.BYE_ACK, bye))
    qtbot.waitUntil(lambda: board.reader.receive_snapshot()["processed_count"] == count + 1)
    if point == "between":
        inject()
    ports[0].append_inbound(ack(mfr.BYE_DONE, bye))
    qtbot.waitUntil(lambda: board.ser is None and button.isEnabled())
    assert not trial.em.get_execution_resume_eligibility().get("review_dispense")
    button.click()
    assert ports[1].writes[0][2] == mfr.HELLO
    ports[1].append_inbound(ack(mfr.HELLO_ACK, board._next_ctl_seq32 - 1,
                                _tlv(mfr.ACK_TLV_CAPABILITIES, struct.pack("<I", caps))))
    qtbot.waitUntil(ctrl.model.machine_model.is_connected)
    ports[1].append_inbound(_idle_frame(456, 0))
    qtbot.waitUntil(lambda: board.reader.receive_snapshot()["processed_count"] == 2)
    qtbot.waitUntil(lambda: not ctrl.dispense_verification_pending())
    label = window.delivery_recovery_label.text()
    offered = bool(trial.em.get_execution_resume_eligibility().get("review_dispense"))
    if offered:
        assert "review available" in label
        model = ctrl.model.machine_model
        model.motors_enabled = model.motors_homed = True
        assert not ctrl.dispense_review_blocker()
        assert ctrl.review_interrupted_dispense(trial.em, lambda _: True)
    else:
        assert "unresolved" in label and snapshot(trial.em) == held
    for _ in range(2):
        _, em = _open(trial.factory, trial.em)
        row = _delivery(trial, em)
        if not offered:
            assert snapshot(em) == held and not em.get_execution_resume_eligibility()["can_activate_runtime"]
        assert not em.get_execution_resume_eligibility().get("review_dispense")
    assert [f[2] for port in ports for f in port.writes] == [mfr.CLEAR_QUEUE, mfr.GOODBYE, mfr.HELLO]
    assert len(trial.sends) == 1 and not trial.credits
    assert (offered, row["credited"], row["outstanding"]) == (
        (True, 6, 4) if kind == "six" else (False, None, None)
    )
