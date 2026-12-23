from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace

import pytest

import Controller as controller_mod
from ApplicationComposition import ExperimentalFeatures, PRODUCTION_RUNTIME_CONTEXT
from Controller import Controller


def test_usb_port_classification_runs_with_only_the_standard_library(tmp_path):
    module_path = Path(controller_mod.__file__).with_name("PortClassification.py")
    (tmp_path / module_path.name).write_bytes(module_path.read_bytes())
    probe = """
import sys
sys.path.insert(0, ".")
from PortClassification import classify_usb_port

assert classify_usb_port(vid="10c4", pid="ea60", description="Scale") == "mcu"
assert classify_usb_port(vid="067b", pid="23a3") == "balance"
assert classify_usb_port(vid=None, pid=None) is None
"""
    subprocess.run(
        [sys.executable, "-I", "-S", "-B", "-c", probe],
        cwd=tmp_path,
        check=True,
        timeout=30,
    )


class Emitter:
    def __init__(self):
        self.calls = []

    def emit(self, *args):
        self.calls.append(args)


class _CommandService:
    def __init__(self):
        self.connect_calls = []
        self.disconnect_calls = 0

    def connect_balance(self, port):
        self.connect_calls.append(port)
        return SimpleNamespace(accepted=True, detail="")

    def disconnect_balance(self):
        self.disconnect_calls += 1
        return SimpleNamespace(accepted=True, detail="")


def _experimental_controller(
    service=None,
    machine_port="",
    machine_log_port=None,
    resolved_machine_log_port=None,
    machine_log_identity=None,
):
    controller = Controller.__new__(Controller)
    controller.runtime_context = PRODUCTION_RUNTIME_CONTEXT
    controller.experimental_features = ExperimentalFeatures(True)
    controller._experimental_balance_service = service or _CommandService()
    controller._experimental_balance_ports = ()
    controller._experimental_balance_connection_snapshot = None
    controller._experimental_balance_last_reading = None
    controller.machine = SimpleNamespace(
        get_machine_port=lambda: machine_port,
        get_machine_log_port=lambda: machine_log_port,
        get_resolved_machine_log_port=lambda: resolved_machine_log_port,
        get_machine_log_port_identity=lambda: machine_log_identity,
    )
    controller.error_occurred_signal = Emitter()
    controller.experimental_balance_connection_changed = Emitter()
    controller.experimental_balance_reading_received = Emitter()
    controller.experimental_balance_error_occurred = Emitter()
    return controller


def test_classify_port_mcu_and_balance():
    c = Controller.__new__(Controller)
    c._port_info = {
        "COM_MCU": SimpleNamespace(device="COM_MCU", vid=0x0483, description="STM", manufacturer="STMicroelectronics"),
        "COM_BAL": SimpleNamespace(device="COM_BAL", vid=None, description="usb serial balance", manufacturer=""),
    }

    assert Controller._classify_port(c, "COM_MCU") == "mcu"
    assert Controller._classify_port(c, "COM_BAL") == "balance"


def test_connect_machine_rejects_balance_port():
    c = Controller.__new__(Controller)
    c.error_occurred_signal = Emitter()
    c.machine = SimpleNamespace(connect_board=lambda port: (_ for _ in ()).throw(AssertionError("should not connect")))
    c._port_info = {
        "COMX": SimpleNamespace(device="COMX", vid=None, description="ohaus scale", manufacturer="")
    }
    Controller.connect_machine(c, "COMX")
    assert "BALANCE/scale" in c.error_occurred_signal.calls[0][1]


def test_connect_balance_rejects_mcu_port():
    c = Controller.__new__(Controller)
    c.error_occurred_signal = Emitter()
    c.balance = SimpleNamespace(connect_balance=lambda port: (_ for _ in ()).throw(AssertionError("should not connect")))
    c._port_info = {
        "COMY": SimpleNamespace(device="COMY", vid=0x0483, description="STM32", manufacturer="stmicro")
    }
    Controller.connect_balance(c, "COMY")
    assert "looks like the MCU" in c.error_occurred_signal.calls[0][1]


def test_classify_port_refreshes_from_comports_when_not_cached(monkeypatch):
    c = Controller.__new__(Controller)
    c._port_info = {}
    monkeypatch.setattr(
        controller_mod,
        "comports",
        lambda: [SimpleNamespace(device="COM9", vid=0x0483, description="stm32", manufacturer="")],
    )
    assert Controller._classify_port(c, "COM9") == "mcu"


@pytest.mark.parametrize(
    "metadata,expected",
    [
        ({"description": "prolific usb-to-serial"}, "balance"),
        ({"description": "OHAUS scale"}, "balance"),
        ({"manufacturer": "STMICROELECTRONICS"}, "mcu"),
        ({"product": "CP2102"}, "mcu"),
        ({"vid": 0x0483}, "mcu"),
        ({"vid": "10C4", "pid": "EA60"}, "mcu"),
        ({"vid": "0x067B", "pid": "23A3"}, "balance"),
        ({"vid": 0x067B, "pid": 0x23A3, "product": "CP2102"}, "mcu"),
        ({"vid": 0x067B, "pid": 0x1234}, None),
        ({"vid": "invalid", "product": None}, None),
    ],
)
def test_classify_port_case_insensitive_heuristics(monkeypatch, metadata, expected):
    c = Controller.__new__(Controller)
    c._port_info = {"COMZ": SimpleNamespace(device="COMZ", **metadata)}

    def unexpected_enumeration():
        pytest.fail("cached metadata should avoid enumeration")

    monkeypatch.setattr(controller_mod, "comports", unexpected_enumeration)

    assert Controller._classify_port(c, "COMZ") == expected


def test_unknown_metadata_allows_explicit_legacy_connections(monkeypatch):
    controller = Controller.__new__(Controller)
    controller.error_occurred_signal = Emitter()
    controller._port_info = {}
    machine_calls = []
    balance_calls = []
    controller.machine = SimpleNamespace(connect_board=machine_calls.append)
    controller.balance = SimpleNamespace(connect_balance=balance_calls.append)
    monkeypatch.setattr(controller_mod, "comports", lambda: [])

    controller.connect_machine("COM_MCU")
    controller.connect_balance("COM_BAL")

    assert machine_calls == ["COM_MCU"]
    assert balance_calls == ["COM_BAL"]
    assert controller.error_occurred_signal.calls == []


def test_experimental_listing_filters_mcu_unknown_and_prefers_by_id(monkeypatch):
    ports = [
        SimpleNamespace(
            device="/dev/ttyUSB0",
            vid=0x10C4,
            pid=0xEA60,
            description="USB scale",  # Contradicts the MCU VID/PID.
            manufacturer="Silicon Labs",
            product="CP2102",
            serial_number="mcu",
        ),
        SimpleNamespace(
            device="/dev/ttyUSB1",
            vid=0x067B,
            pid=0x23A3,
            description="USB-Serial Controller",
            manufacturer="Prolific Technology Inc.",
            product="USB-Serial Controller",
            serial_number="balance",
        ),
        SimpleNamespace(
            device="/dev/ttyUSB2",
            vid=0x1234,
            pid=0x5678,
            description="Sartorius scale adapter",
            manufacturer="",
            product="",
            serial_number=None,
        ),
        SimpleNamespace(
            device="/dev/ttyUSB3",
            vid=0x9999,
            pid=0x0001,
            description="Generic serial adapter",
            manufacturer="Unknown",
            product="UART",
            serial_number=None,
        ),
        SimpleNamespace(
            device="/dev/ttyAMA0",
            vid=None,
            pid=None,
            description="Prolific",
            manufacturer="Prolific",
            product="",
            serial_number=None,
        ),
    ]
    alias = "/dev/serial/by-id/usb-Prolific_balance-if00-port0"
    monkeypatch.setattr(controller_mod, "comports", lambda: ports)
    monkeypatch.setattr(
        controller_mod,
        "_serial_by_id_aliases",
        lambda: {
            controller_mod._resolved_serial_path("/dev/ttyUSB1"): (alias,)
        },
    )
    controller = _experimental_controller()

    listed = controller.list_experimental_balance_ports()

    assert [item.system_device for item in listed] == [
        "/dev/ttyUSB2",
        "/dev/ttyUSB1",
    ]
    prolific = next(item for item in listed if item.vid_pid == "067b:23a3")
    assert prolific.device_path == alias
    assert prolific.by_id_paths == (alias,)


def test_experimental_listing_excludes_active_machine_even_with_balance_metadata(
    monkeypatch,
):
    monkeypatch.setattr(
        controller_mod,
        "comports",
        lambda: [
            SimpleNamespace(
                device="COM7",
                vid=0x067B,
                pid=0x23A3,
                description="Prolific balance",
                manufacturer="Prolific",
                product="USB serial",
                serial_number="same",
            )
        ],
    )
    monkeypatch.setattr(controller_mod, "_serial_by_id_aliases", lambda: {})
    controller = _experimental_controller(machine_port="COM7")

    assert controller.list_experimental_balance_ports() == ()


def test_experimental_listing_does_not_reserve_unvalidated_stale_log_preference(
    monkeypatch,
):
    alias = "/dev/serial/by-id/usb-Silicon_Labs_CP2102-if00-port0"
    system_device = "/dev/ttyUSB0"
    monkeypatch.setattr(
        controller_mod,
        "comports",
        lambda: [
            SimpleNamespace(
                device=system_device,
                vid=0x067B,
                pid=0x23A3,
                description="Prolific balance",
                manufacturer="Prolific",
                product="USB serial",
                serial_number="misleading",
            )
        ],
    )
    monkeypatch.setattr(controller_mod, "_serial_by_id_aliases", lambda: {})
    monkeypatch.setattr(
        controller_mod,
        "_resolved_serial_path",
        lambda path: system_device if str(path) in {alias, system_device} else str(path),
    )
    service = _CommandService()
    controller = _experimental_controller(
        service=service,
        machine_log_port=alias,
    )

    listed = controller.list_experimental_balance_ports()

    assert [item.system_device for item in listed] == [system_device]
    assert controller.connect_experimental_balance(system_device) is True
    assert service.connect_calls == [system_device]


def test_experimental_listing_reserves_validated_mcu_log_identity(
    monkeypatch,
):
    alias = "/dev/serial/by-id/usb-Silicon_Labs_CP2102-if00-port0"
    system_device = "/dev/ttyUSB0"
    monkeypatch.setattr(
        controller_mod,
        "comports",
        lambda: [
            SimpleNamespace(
                device=system_device,
                vid=0x067B,
                pid=0x23A3,
                description="Prolific balance",
                manufacturer="Prolific",
                product="USB serial",
                serial_number="misleading",
            )
        ],
    )
    monkeypatch.setattr(controller_mod, "_serial_by_id_aliases", lambda: {})
    monkeypatch.setattr(
        controller_mod,
        "_resolved_serial_path",
        lambda path: system_device if str(path) in {alias, system_device} else str(path),
    )
    identity = SimpleNamespace(
        requested_path=alias,
        system_device=system_device,
        by_id_paths=(alias,),
    )
    controller = _experimental_controller(machine_log_identity=identity)

    assert controller.list_experimental_balance_ports() == ()


def test_experimental_connect_requires_fresh_listed_path(monkeypatch):
    service = _CommandService()
    controller = _experimental_controller(service)
    info = SimpleNamespace(
        device="COM8",
        vid=0x067B,
        pid=0x23A3,
        description="Prolific",
        manufacturer="Prolific",
        product="USB serial",
        serial_number="balance",
    )
    monkeypatch.setattr(controller_mod, "comports", lambda: [info])
    monkeypatch.setattr(controller_mod, "_serial_by_id_aliases", lambda: {})

    assert controller.connect_experimental_balance("") is False
    assert controller.connect_experimental_balance("COM-stale") is False
    assert service.connect_calls == []

    assert controller.connect_experimental_balance("COM8") is True
    assert service.connect_calls == ["COM8"]
    assert controller.disconnect_experimental_balance() is True
    assert service.disconnect_calls == 1


def test_experimental_disabled_does_not_enumerate(monkeypatch):
    controller = _experimental_controller()
    controller.experimental_features = ExperimentalFeatures(False)
    controller._experimental_balance_service = None
    monkeypatch.setattr(
        controller_mod,
        "comports",
        lambda: (_ for _ in ()).throw(AssertionError("must not enumerate")),
    )

    assert controller.list_experimental_balance_ports() == ()
    assert controller.connect_experimental_balance("COM8") is False


def test_experimental_events_are_cached_and_reemitted():
    controller = _experimental_controller()
    snapshot = object()
    reading = object()
    error = SimpleNamespace(detail="read failed")

    controller._on_experimental_balance_connection_changed(snapshot)
    controller._on_experimental_balance_reading_received(reading)
    controller._on_experimental_balance_error_occurred(error)

    assert controller.get_experimental_balance_connection_snapshot() is snapshot
    assert controller.get_experimental_balance_last_reading() is reading
    assert controller.experimental_balance_connection_changed.calls == [(snapshot,)]
    assert controller.experimental_balance_reading_received.calls == [(reading,)]
    assert controller.experimental_balance_error_occurred.calls == [(error,)]
    assert controller.error_occurred_signal.calls[-1] == (
        "Experimental Balance Error",
        "read failed",
    )
