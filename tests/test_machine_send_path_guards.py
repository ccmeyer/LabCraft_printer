from types import SimpleNamespace

from Machine_FreeRTOS import Command, Machine


def test_write_frame_with_closed_serial_emits_error_without_crash(qapp, test_profile, fake_serial_main):
    machine = Machine(SimpleNamespace(), profile=test_profile)
    errors = []
    machine.error_occurred.connect(errors.append)

    command = Command(1, "OPEN_GRIPPER", 0, 0, 0)
    ok = machine.send_command_to_board(command)
    assert ok is False
    assert errors

    machine.ser = fake_serial_main
    machine.ser.close()
    ok2 = machine.send_command_to_board(command)
    assert ok2 is False
    assert len(errors) >= 2
