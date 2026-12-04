import time
from types import SimpleNamespace

import pytest

import Machine_FreeRTOS as mfr
from Machine_FreeRTOS import Machine


def test_clear_queue_preserves_live_serial_input(qapp, test_profile, fake_serial_main):
    machine = Machine(SimpleNamespace(), profile=test_profile)
    machine.ser = fake_serial_main
    machine._start_ack_wait = lambda *args, **kwargs: None

    assert machine.clear_command_queue() is True

    assert fake_serial_main.reset_input_buffer_calls == 0
    assert fake_serial_main.writes == [
        mfr.build_frame(mfr.CLEAR_QUEUE, machine._control_seq_base)
    ]


def test_clear_ack_timeout_does_not_disconnect_transport(qapp, test_profile, fake_serial_main):
    machine = Machine(SimpleNamespace(), profile=test_profile)
    machine.ser = fake_serial_main
    machine._start_ack_wait = lambda *args, **kwargs: None
    connection_losses = []
    machine.serial_connection_lost.connect(connection_losses.append)

    machine.clear_command_queue()
    machine._on_clear_ack(timed_out=True)

    assert machine.ser is fake_serial_main
    assert fake_serial_main.is_open is True
    assert connection_losses == []
    assert machine._waiting_for_post_clear_status is True


def test_clear_queue_timeout_keeps_tx_blocked_until_clear_status(qapp, test_profile, fake_serial_main):
    machine = Machine(SimpleNamespace(), profile=test_profile)
    machine.ser = fake_serial_main
    machine.command_queue.add_command("WAIT", 1, 0, 0)

    machine.clear_command_queue()
    machine._on_clear_ack(timed_out=True)

    assert machine._tx_paused is True
    assert machine._waiting_for_post_clear_status is True
    assert len(machine.command_queue.queue) == 0

    machine.update_status({"cmd_depth": 1, "Current_command": 9, "Last_completed": 8})
    assert machine._tx_paused is True

    machine.update_status(
        {
            "cmd_depth": 0,
            "Current_command": 9,
            "Last_completed": 8,
            "Last_retired": 9,
            "Transport_paused": False,
        }
    )
    assert machine._tx_paused is False


def test_clear_queue_handler_fires_after_status_confirmation(qapp, test_profile, fake_serial_main):
    machine = Machine(SimpleNamespace(), profile=test_profile)
    machine.ser = fake_serial_main
    payloads = []

    machine.clear_command_queue(handler=lambda payload: payloads.append(dict(payload or {})))
    machine._on_clear_ack(timed_out=False)

    assert payloads == []

    machine.update_status(
        {
            "cmd_depth": 0,
            "Current_command": 9,
            "Last_completed": 8,
            "Last_retired": 9,
            "Transport_paused": False,
        }
    )

    assert payloads == [
        {
            "ack_received": True,
            "ack_timed_out": False,
            "status_confirmed": True,
            "status_timed_out": False,
        }
    ]


def test_clear_queue_confirmation_realigns_host_command_counter(qapp, test_profile, fake_serial_main):
    machine = Machine(SimpleNamespace(), profile=test_profile)
    machine.ser = fake_serial_main
    for idx in range(12):
        machine.command_queue.add_command("WAIT", idx + 1, 0, 0)

    machine.clear_command_queue()
    machine._on_clear_ack(timed_out=False)
    assert machine.command_queue.command_number == 12

    machine.update_status(
        {
            "cmd_depth": 0,
            "Current_command": 7,
            "Last_completed": 6,
            "Last_retired": 7,
            "Transport_paused": False,
        }
    )

    assert machine.command_queue.command_number == 7
    next_command = machine.wait_ms(10)
    assert next_command.command_number == 8


def test_clear_queue_handler_reports_late_status_confirmation_after_ack_timeout(qapp, test_profile, fake_serial_main):
    machine = Machine(SimpleNamespace(), profile=test_profile)
    machine.ser = fake_serial_main
    payloads = []

    machine.clear_command_queue(handler=lambda payload: payloads.append(dict(payload or {})))
    machine._on_clear_ack(timed_out=True)

    assert payloads == []

    machine.update_status(
        {
            "cmd_depth": 0,
            "Current_command": 9,
            "Last_completed": 8,
            "Last_retired": 9,
            "Transport_paused": False,
        }
    )

    assert payloads == [
        {
            "ack_received": False,
            "ack_timed_out": True,
            "status_confirmed": True,
            "status_timed_out": False,
        }
    ]


@pytest.mark.parametrize("depth_fields", [{"cmd_depth": 1}, {}], ids=["busy", "missing-depth"])
def test_clear_queue_handler_reports_unconfirmed_clear_after_status_timeout(qapp, test_profile, fake_serial_main, depth_fields):
    machine = Machine(SimpleNamespace(), profile=test_profile)
    machine.ser = fake_serial_main
    payloads = []

    machine.clear_command_queue(handler=lambda payload: payloads.append(dict(payload or {})))
    machine._on_clear_ack(timed_out=True)
    machine._wait_for_clear_status_deadline = time.time() - 1

    machine.update_status(
        {
            **depth_fields,
            "Current_command": 9,
            "Last_completed": 8,
            "Last_retired": 9,
            "Transport_paused": False,
        }
    )

    assert payloads == [
        {
            "ack_received": False,
            "ack_timed_out": True,
            "status_confirmed": False,
            "status_timed_out": True,
        }
    ]


def test_clear_waits_for_depth_bearing_status_frame(qapp, test_profile, fake_serial_main, tmp_path):
    machine = Machine(SimpleNamespace(), profile=test_profile, black_box_log_dir=tmp_path)
    machine.ser = fake_serial_main
    completed = []
    machine.command_queue.command_number = 12
    machine.clear_command_queue(handler=completed.append)
    machine._on_any_ack({"ack_cmd": mfr.CLEAR_ACK, "seq32": machine._pending_clear_request["seq32"]})

    # Both MCU status chunks carry the command counters and pause flag.
    def u32(tag, value):
        return bytes([tag, 4]) + value.to_bytes(4, "little")

    common = (u32(mfr.TAG_CURR_CMD, 9) + u32(mfr.TAG_LAST_CMD, 8)
              + u32(mfr.TAG_LAST_RETIRED_CMD, 9) + bytes([mfr.TAG_TRANSPORT_PAUSED, 1, 0]))
    for payload in (common + u32(mfr.TAG_X_POS, 100), common + bytes([mfr.TAG_CMD_DEPTH, 1, 0])):
        machine.update_status(mfr.parse_tlv_payload(payload))
        assert completed == []
        assert machine._tx_paused
        assert machine.command_queue.command_number == 12

    empty = mfr.parse_tlv_payload(common + u32(mfr.TAG_CMD_DEPTH, 0))
    machine.update_status(empty)
    machine.update_status(empty)
    assert [result["status_confirmed"] for result in completed] == [True]
    assert not machine._tx_paused
    assert machine.command_queue.command_number == 9


@pytest.mark.parametrize("status", [
    {"cmd_depth": False, "Current_command": 0, "Last_retired": 0, "Transport_paused": False},
    {"cmd_depth": 0.0, "Current_command": 0, "Last_retired": 0, "Transport_paused": False},
    {"cmd_depth": 0, "Transport_paused": False},
    {"cmd_depth": 0, "Current_command": 0, "Transport_paused": False},
    {"cmd_depth": 0, "Last_retired": 0, "Transport_paused": False},
    {"cmd_depth": 0, "Current_command": 0, "Last_retired": 0},
    {"cmd_depth": 0, "Current_command": 0, "Last_retired": 1, "Transport_paused": False},
    {"cmd_depth": 0, "Current_command": 0, "Last_retired": 0, "Transport_paused": True},
], ids=["boolean-depth", "float-depth", "no-counters", "no-retired-or-completed",
        "no-current", "no-pause-flag", "counters-differ", "paused"])
def test_clear_requires_corroborating_status(qapp, test_profile, fake_serial_main, tmp_path, status):
    machine = Machine(SimpleNamespace(), profile=test_profile, black_box_log_dir=tmp_path)
    machine.ser = fake_serial_main
    completed = []
    machine.clear_command_queue(handler=completed.append)
    machine._on_any_ack({"ack_cmd": mfr.CLEAR_ACK, "seq32": machine._pending_clear_request["seq32"]})
    machine.update_status(status)
    assert completed == []
    assert machine._tx_paused

    # Retain the existing last-completed fallback when last-retired is absent.
    machine.update_status({"cmd_depth": 0, "Current_command": 0, "Last_completed": 0, "Transport_paused": False})
    assert [result["status_confirmed"] for result in completed] == [True]


def test_first_status_after_hello_cannot_release_pending_clear(qapp, test_profile, fake_serial_main, tmp_path):
    machine = Machine(SimpleNamespace(), profile=test_profile, black_box_log_dir=tmp_path)
    machine.ser = fake_serial_main
    machine._on_hello_ack({"capabilities": mfr.REQUIRED_TRANSPORT_CAPS})
    machine.clear_command_queue()
    machine.update_status({"Current_command": 0, "Last_retired": 0, "Transport_paused": False})
    assert machine._tx_paused
    machine._on_any_ack({"ack_cmd": mfr.CLEAR_ACK, "seq32": machine._pending_clear_request["seq32"]})
    machine.update_status({"cmd_depth": 0, "Current_command": 0, "Last_retired": 0, "Transport_paused": False})
    assert not machine._tx_paused
    machine.disconnect_handler()


def test_global_accel_helpers_fail_fast_with_clear_error(qapp, test_profile, fake_serial_main):
    machine = Machine(SimpleNamespace(), profile=test_profile)
    machine.ser = fake_serial_main
    errors = []
    machine.error_occurred.connect(errors.append)

    assert machine.change_acceleration(16000) is False
    assert machine.reset_acceleration() is False

    assert "CHANGE_ACCEL is not supported" in errors[0]
    assert "RESET_ACCEL is not supported" in errors[1]
