"""Independent rack failure checks. With --runxfail every rule must pass.

These tests exercise the application's real buttons and queue with a fake
wire. Never interpret a reproduced defect as permission to use a rack.
"""

from types import SimpleNamespace

import pytest

import Machine_FreeRTOS as mfr
from Model import PrinterHead, StockSolution
from View import RackBox
from hil_rack import SEAT, machine, rack_run
from tools.qualification.hil.array_observer import snapshot


class TransferViolation(AssertionError):
    """A specific observable violation, distinct from harness errors."""


# Temporary until the separate app correction is independently reviewed.
# Harness failures and unexpected passes must never count as a reproduction.
known_defect = pytest.mark.xfail(strict=True, raises=TransferViolation,
                                 reason="HIL-9X rack transfer correction pending")


def require_stop(ok, reason):
    if not ok:
        raise TransferViolation(reason)


def start_from(run, direction):
    if direction == "return":
        # Reach the return boundary by exercising the app, including
        # its four real saved credits. Do not force either inventory.
        run.click()
        run.drain()
        run.inventory(True)
        run.controller.print_array(evap_plate_dock_confirmed=True)
        run.drain()
        assert len(run.credits) == 4
        assert snapshot(run.experiment).decode()[0].state.value == "completed"
    else:
        run.inventory(False)


def at_handoff(run, direction):
    start_from(run, direction)
    run.click()
    handoff = "OPEN_GRIPPER" if direction == "return" else "CLOSE_GRIPPER"
    for _ in range(10):
        if run.queue[0].command_type == handoff:
            break
        run.retire()
    cmd = run.queue[0]
    assert run.position == SEAT and cmd.command_type == handoff
    assert cmd.status == "Sent" and cmd.frame in run.wire.writes
    return cmd.command_number


def no_work_since(run, index):
    leaked = [k for k in run.sent[index:] if k not in ("CLEAR_QUEUE", "PAUSE")]
    require_stop(not leaked, f"Dependent commands reached the wire: {leaked}")
    require_stop(not any(cmd.status == "Added" for cmd in run.queue), "Unsent work still queued")


@pytest.mark.parametrize("direction", ["pickup", "return"])
@known_defect
@pytest.mark.parametrize("failure", ["entry", "seat", "handoff", "withdraw", "other_grip"])
def test_refused_step(rack_run, direction, failure, monkeypatch):
    run = rack_run
    start_from(run, direction)
    saved = snapshot(run.experiment)
    pickup = direction == "pickup"
    target = {"entry": 14000 if pickup else 8000, "seat": 5000,
              "withdraw": 8000 if pickup else 14000}.get(failure)
    handoff = "CLOSE_GRIPPER" if pickup else "OPEN_GRIPPER"
    if failure == "other_grip":
        handoff = "OPEN_GRIPPER" if pickup else "CLOSE_GRIPPER"
    original = run.board.add_command_to_queue
    refused = []

    def intercept(kind, a, b, *args, **kwargs):
        block = kind == handoff if target is None else (kind, a, b) == ("ABSOLUTE_XY", target, 5000)
        if block:
            refused.append(len(run.sent))
            return False
        return original(kind, a, b, *args, **kwargs)

    monkeypatch.setattr(run.board, "add_command_to_queue", intercept)
    run.click()
    run.board.pump_send_queue()
    assert len(refused) == 1
    assert snapshot(run.experiment) == saved
    no_work_since(run, refused[0])
    # Sent work needs recovery. A queue pump must not revive a discarded prefix.
    assert not run.queue or run.controller.get_queue_clear_state()["state"] in ("pending", "uncertain")
    assert (run.rack.gripper_printer_head is run.head) == (not pickup)
    if not run.queue and run.controller.get_queue_clear_state()["state"] == "idle":
        run.inventory(not pickup)


@pytest.mark.parametrize("failure", ["denied", "outside", "seat", "withdraw"])
@known_defect
def test_cannot_print_after_failed_pickup(rack_run, failure, monkeypatch):
    run = rack_run
    saved = snapshot(run.experiment)
    c = run.controller
    # Allow a separate Print Array request to demonstrate whether the app
    # would actually bind and transmit a tracked dispense with false ownership.
    if failure == "denied":
        def authorize(req):
            return SimpleNamespace(allowed=req.target_key != "rack:primary",
                                   reason_code="denied", message="Rack target denied")
        c.saved_target_authorizer.authorize.side_effect = authorize
    elif failure == "outside":
        run.rack.slots[0].assign_coordinates(13000, 5000, 8000)  # approach X=22000
    else:
        move = run.board.set_absolute_XY

        def xy(x, y, **kwargs):
            if (x, y) == (5000 if failure == "seat" else 8000, 5000):
                return False
            return move(x, y, **kwargs)

        monkeypatch.setattr(run.board, "set_absolute_XY", xy)
    run.click()
    if c.get_queue_clear_state()["state"] == "idle":
        run.drain()
    assert c.error_occurred_signal.calls
    index = len(run.sent)
    c.print_array(evap_plate_dock_confirmed=True)
    run.board.pump_send_queue()
    if c.get_array_run_state() == "running":
        run.drain()
    require_stop(not run.dispatches,
                 f"{len(run.dispatches)} tracked dispenses after {failure} failure, grip events {run.grips}")
    no_work_since(run, index)
    assert not run.credits and snapshot(run.experiment) == saved
    assert not any(k == "CLOSE_GRIPPER" and pos != SEAT for k, pos in run.grips)


@pytest.mark.parametrize("direction", ["pickup", "return"])
@pytest.mark.parametrize("order", ["before_clear", "after_ack", "cancelled"])
@known_defect
def test_clear_cannot_prove_withdrawal(rack_run, direction, order):
    run = rack_run
    c = run.controller
    handoff = at_handoff(run, direction)
    saved = snapshot(run.experiment)
    sent = [cmd for cmd in run.queue if cmd.status == "Sent"]
    for cmd in sent:
        run.board._on_queue_ack(cmd.command_number, {"ack_result": "accepted"})
    if order == "before_clear":
        run.retire()
    assert c.pause_commands() and c.clear_command_queue(confirmed=True)
    index = len(run.sent)
    run.board._on_clear_ack()
    run.last = sent[-1].command_number
    completed = handoff - int(order == "cancelled")
    for _ in range(2):
        run.report(completed=completed, Last_retired=run.last)
    assert c.get_queue_clear_state()["state"] == "idle" and not run.queue
    assert run.position == SEAT and snapshot(run.experiment) == saved
    # Even if handoff completed, the head has not cleared the rack.
    run.click()
    run.board.pump_send_queue()
    no_work_since(run, index)
    c.print_array(evap_plate_dock_confirmed=True)
    run.board.pump_send_queue()
    no_work_since(run, index)
    assert snapshot(run.experiment) == saved


@known_defect
def test_delayed_handoff_cannot_credit_replacement(rack_run):
    run = rack_run
    other = PrinterHead(StockSolution("other", "Other", 1.0, "x"))
    other.printer_head_id = "other-head"
    run.rack.update_slot_with_printer_head(1, other)
    run.ui.model.printer_head_manager = SimpleNamespace(get_unassigned_printer_heads=lambda: [])
    at_handoff(run, "pickup")
    choice = SimpleNamespace(currentText=lambda: "Slot 2: " + other.get_display_stock_name())
    RackBox.create_swap_callback(run.ui, 0, choice)()
    if not run.rack.slots[0].confirmed:
        run.click()
    if run.controller.get_queue_clear_state()["state"] == "idle":
        run.drain()
    require_stop(run.rack.gripper_printer_head is not other, "Late Close credited a different head")
    assert run.rack.expected_gripper_printer_head is not other


@pytest.mark.parametrize("state", ["unhomed", "clear", "busy", "disabled"])
def test_manual_entry_guard(rack_run, state):
    run = rack_run
    if state == "unhomed":
        run.mm.reset_home_status()
    elif state == "clear":
        assert run.controller.clear_command_queue(confirmed=True)
        run.board._on_clear_ack()
    elif state == "busy":
        run.board.wait_ms(10)
    else:
        run.mm.motors_enabled = False
    before = run.sent, list(run.queue)
    run.click()
    assert (run.sent, list(run.queue)) == before
    run.inventory(False)


@pytest.mark.parametrize("state", ["empty", "unhomed", "clear", "exception", "refused_camera"])
@known_defect
def test_queued_sequence_cannot_claim_success_or_leak(rack_run, state, monkeypatch):
    run = rack_run
    c = run.controller
    if state == "empty":
        run.rack.update_slot_with_printer_head(0, None)
    elif state == "unhomed":
        run.mm.reset_home_status()
    elif state == "clear":
        assert c.clear_command_queue(confirmed=True)
        run.board._on_clear_ack()
    elif state == "exception":
        def unavailable(slot):
            raise RuntimeError("Synthetic missing coordinates")
        monkeypatch.setattr(run.rack, "get_slot_coordinates", unavailable)
    else:
        move = c.move_to_location

        def refuse_camera(name, *args, **kwargs):
            return False if name == "camera" else move(name, *args, **kwargs)

        monkeypatch.setattr(c, "move_to_location", refuse_camera)
    index = len(run.sent)
    run.sequence()
    if state == "clear":
        run.report()
    run.board.pump_send_queue()
    if c.get_queue_clear_state()["state"] == "idle":
        run.drain()
    require_stop(not c.sequence_completed.emit.called, "Queued failure reported success")
    no_work_since(run, index)
    c.sequence_error.emit.assert_called_once()
    assert not run.queue and not run.dispatches


@pytest.mark.parametrize("cause", [pytest.param("clear", marks=known_defect), "disconnect"])
def test_gripper_prompt_interruption(rack_run, cause):
    run = rack_run
    board = run.board
    board._gripper_ack_required = True
    prompts = []

    def interrupt(action):
        prompts.append(action)
        if cause == "clear":
            run.controller.clear_command_queue(confirmed=True)
            board._on_clear_ack()
        else:
            board._clear_transport_after_unclean_serial_loss()
            run.controller.update_machine_connection_status(False)
        # The old dialog returns after the operation has been invalidated.
        board.confirm_gripper_ready()

    board.require_gripper_confirmation.connect(interrupt)
    run.click()
    assert prompts == ["OPEN"] and run.sent[0] == "OPEN_GRIPPER"
    if cause == "clear":
        run.last = 41
        run.report()
    else:
        assert not run.mm.is_connected() and not run.mm.motors_are_homed()
    board.pump_send_queue()
    no_work_since(run, 1)
    assert run.rack.gripper_printer_head is None


def test_array_and_rack_requests_cannot_overlap(rack_run):
    run = rack_run
    c = run.controller
    initial = snapshot(run.experiment)
    c.print_array(evap_plate_dock_confirmed=True)
    assert not run.sent and not run.queue and snapshot(run.experiment) == initial
    run.click()
    pending = run.sent, list(run.queue)
    run.click()
    assert (run.sent, list(run.queue)) == pending
    run.drain()
    run.inventory(True)

    before = run.sent
    assert c.get_evap_plate_dock_check_context()["required"]
    c.print_array()
    assert run.sent == before and not run.queue and snapshot(run.experiment) == initial
    c.print_array(evap_plate_dock_confirmed=True)
    assert c.get_array_run_state() == "running"
    for _ in range(12):
        if run.dispatches:
            break
        run.retire()
    assert len(run.dispatches) == 1
    pending = run.sent, list(run.queue)
    run.click()
    assert (run.sent, list(run.queue)) == pending
    assert run.rack.gripper_printer_head is run.head
    run.drain()
    run.inventory(True)
    assert len(run.credits) == 4


@known_defect
def test_refused_resume_leaves_no_transfer(rack_run, monkeypatch):
    run = rack_run
    c = run.controller
    assert c.pause_commands()
    send = run.wire.write

    def refuse(frame):
        if frame[2] == mfr.CMD_MAP["RESUME"]:
            raise OSError("Synthetic Resume refusal")
        return send(frame)

    with monkeypatch.context() as patch:
        patch.setattr(run.wire, "write", refuse)
        run.click()
    assert run.sent == ["PAUSE"]
    assert c.resume_commands()
    index = len(run.sent)
    run.report()
    no_work_since(run, index)
    run.inventory(False)
