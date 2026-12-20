"""The first inhibited Pressure v2 SAFE must see an idle post-HELLO queue."""
import json
from pathlib import Path
import re
from types import SimpleNamespace

import pytest

from tools import hil_pilot_contract as contract, run_selftest as uart
from test_run_selftest_trace import (
    ChunkedFakeSerial, FakeClock, _basic_run_args, _bye_ack, _bye_done, _queue_ack,
    _reset_report, _selftest_done,
)

RUN = int(1700000000.0 * 1000) & 0xFFFFFFFF


def hello(run=RUN):
    return uart.build_control(uart.CMD_HELLO_ACK, 1, run, bytes([uart.TAG_CAPABILITIES, 4, 15, 0, 0, 0]))


def reset(run=RUN):
    partial = _reset_report(uart, seq32=run, seq8=1, include_regulator_context=False)
    return uart.frame_payload(partial[2:-2] + bytes.fromhex("200400000000210400000000"))


def status(chunk=0, busy=None):
    # Derive the unextended layout independently from the actual image source.
    core = Path(__file__).resolve().parents[1] / "firmware/Core"
    names = dict(re.findall(r"(TAG_\w+)\s*=\s*(0x\w+)", (core/"Inc/Comm.h").read_text(encoding="utf8")))
    text = (core/"Src/Comm.cpp").read_text(encoding="utf8")
    body = text.split("payload[idx++] = CMD_STATUS;")[chunk+1].split("PressureProbe::attempt")[0]
    payload = bytearray([2])
    for bits, name in re.findall(r"appendU(8|16|32)\(payload, idx, (TAG_\w+),", body):
        tag, width = int(names[name], 16), int(bits)//8
        payload.extend([tag, width])
        value = int(tag == busy) if 0x50 <= tag <= 0x57 else 7
        payload.extend(value.to_bytes(width, "little"))
    packet = uart.frame_payload(bytes(payload))
    assert len(packet) == (136, 150)[chunk]
    return packet


def startup_check(run):
    return {"name": "passive_startup_status", "pass": True,
            "details": {"run_id": run, "status_payloads": [status()[2:-2].hex()], "wait_us": 64000}}


def collect(tmp_path, monkeypatch, incoming, *, delay=0, fragment=0, success=False):
    clock = FakeClock(step=0.0001)
    monkeypatch.setattr(uart, "time", clock)
    chunks = ([incoming[i:i+fragment] for i in range(0, len(incoming), fragment)]
              if fragment else [incoming])

    class Port(ChunkedFakeSerial):
        received = 0

        @property
        def in_waiting(self):
            return sum(map(len, self._chunks))

        def read(self, n):
            data = super().read(n)
            self.received += len(data)
            if not data:
                clock.now += 0.1
            if self.received == len(incoming):
                clock.now += delay
            return data

        def write(self, data):
            if data[2] == uart.CMD_SELFTEST_START:
                assert success and self.received == len(incoming)
                self._chunks += [bytearray(x) for x in [
                    _queue_ack(uart, 2, 1, uart.ACK_RESULT_ACCEPTED), _selftest_done(uart, RUN),
                    _bye_ack(uart, 3), _bye_done(uart, 3, RUN)]]
            return super().write(data)

    port = Port(chunks)
    monkeypatch.setattr(uart, "serial", SimpleNamespace(Serial=lambda *a, **k: port))
    output = tmp_path / "passive.json"
    args = _basic_run_args(output)
    monkeypatch.setenv("LABCRAFT_PASSIVE_STARTUP", "1")
    monkeypatch.setattr(uart, "build_parser", lambda: SimpleNamespace(parse_args=lambda: args))
    code = uart.main()
    report = json.loads(output.read_bytes())
    checks = {r["name"]: r for r in report["host_checks"]}
    gate = checks["passive_startup_status"]
    assert gate["pass"] is success
    assert report["aborted"] is not success
    assert code == (0 if success else 3)
    sent = [f[2] for f in port.writes]
    if success:
        assert sent == [uart.CMD_HELLO, uart.CMD_SELFTEST_START, uart.CMD_GOODBYE]
        contract.verify_passive_startup(gate, RUN)
    else:
        assert set(sent) == {uart.CMD_HELLO}
        assert gate["details"]["error"]
    return checks, report


@pytest.mark.parametrize("prefix,position,fragment,delay", [
    (0, False, 0, 0), (43, True, 1, 0), (47, True, 19, 0), (0, True, 0, 0.85),
])
def test_only_start_after_queue_status(tmp_path, monkeypatch, prefix, position, fragment, delay):
    prior = status()[-prefix:] if prefix else b""
    data = prior + hello() + reset() + (status(1) if position else b"") + status()
    checks, report = collect(tmp_path, monkeypatch, data, fragment=fragment, delay=delay, success=True)
    assert report["startup_reset_report"]["boot_count"] == 19
    assert checks["selftest_progress_watchdog"]["details"]["frame_counts"]["2"] == 1 + position
    assert checks["passive_startup_status"]["details"]["wait_us"] >= delay * 1_000_000


@pytest.mark.parametrize("case", [
    "missing", "only_prior", "only_position", "duplicate_position", "late", "bad_crc", "partial",
    "wrong_run", "wrong_reset", "duplicate_reset", "unexpected", "short", "wrong_field", "trailing",
    "no_hello", "wrong_caps", "backlog",
])
def test_refuse_without_start(tmp_path, monkeypatch, case):
    q = status()
    data = {
        "missing": hello(), "only_prior": q + hello(), "only_position": hello()+status(1),
        "duplicate_position": hello()+status(1)*2+q, "late": hello()+q,
        "bad_crc": hello()+q[:-1]+bytes([q[-1]^1])+q, "partial": hello()+q[:-1],
        "wrong_run": hello(RUN+1)+q, "wrong_reset": hello()+reset(RUN+1)+q,
        "duplicate_reset": hello()+reset()*2+q, "unexpected": hello()+_bye_ack(uart, 3)+q,
        "short": hello()+uart.frame_payload(q[2:-3]),
        "wrong_field": hello()+uart.frame_payload(b"\x02\x13"+q[4:-2]),
        "trailing": hello()+uart.frame_payload(q[2:-2]+b"\0"),
        "backlog": hello()+q+reset(RUN+1),
        "no_hello": q, "wrong_caps": uart.build_control(uart.CMD_HELLO_ACK, 1, RUN)+q,
    }[case]
    collect(tmp_path, monkeypatch, data, delay=1.01 if case=="late" else 0)


@pytest.mark.parametrize("tag", range(0x50, 0x58))
def test_refuse_busy_or_paused(tmp_path, monkeypatch, tag):
    collect(tmp_path, monkeypatch, hello()+status(busy=tag))


@pytest.mark.parametrize("change", [
    {"run_id": RUN+1}, {"wait_us": True}, {"wait_us": -1}, {"wait_us": 1000000},
    {"status_payloads": []}, {"status_payloads": ["02"]},
])
def test_replay_rejects_incomplete_or_misbound_check(change):
    check = startup_check(RUN)
    check["details"].update(change)
    with pytest.raises(ValueError):
        contract.verify_passive_startup(check, RUN)
