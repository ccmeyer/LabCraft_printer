"""The first SAFE in each Pressure v2 or v3 campaign must see an idle post-HELLO queue."""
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


def bind_startup(stage, run_id):
    stage["passive_startup"] = startup_check(run_id)
    for key in ("safe_validation", "collector_evidence"):
        stage[key]["run_id"] = run_id


def simulate_startup(command, kw, enabled, fault=None):
    """Fake only the collector output. The real worker must select and verify it."""
    if "bash" not in command:
        if "-u" in command:
            assert "LABCRAFT_PASSIVE_STARTUP" not in kw["env"]
        return
    path = Path(command[command.index("--report") + 1])
    gated = enabled and path.parent.name == "candidate-1"
    assert kw["env"].get("LABCRAFT_PASSIVE_STARTUP") == ("1" if gated else None)
    if gated and fault != "missing-startup":
        raw = json.loads(path.read_bytes())
        assert (Path(kw["cwd"]) / "tools/hil_pilot_contract.py").is_file()
        check = startup_check(raw["run_id"] + (fault == "wrong-startup-run"))
        raw["host_checks"].append(check)
        if fault == "duplicate-startup":
            raw["host_checks"].append(check)
        path.write_text(json.dumps(raw))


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


@pytest.mark.parametrize("action,service,eligible", [
    ("safe-pilot", True, True), ("safe-pilot", False, False), ("attended-2104", False, True),
    *((action, False, True) for action in contract.APP_PRESSURE),
    ("attended-2019", False, False), ("attended-2002", False, False), ("roundtrip", False, False),
])
def test_startup_depends_on_scope_and_pinned_image(action, service, eligible):
    for image in (contract.HIL6E_RECORDER_IMAGE, contract.HIL6E_V3_IMAGE, contract.M45_RECORDER_IMAGE,
                  contract.PRODUCTION_SERVICE_IMAGE,
                  contract.REDUCED_HOME_IMAGE, *contract.STAGED_IMAGES.values(), "unknown"):
        profile = contract.pressure_profile(action, image, production_service=service)
        pinned = image in (contract.HIL6E_RECORDER_IMAGE, contract.HIL6E_V3_IMAGE)
        assert profile["candidate_waits_for_idle_status"] is (eligible and pinned)
        assert profile["cp2102_capture"] is (eligible and contract.performance_image(image))


@pytest.mark.parametrize("option", ["production-service", "open-air", "startup", "sustained"])
@pytest.mark.parametrize("version,digest", [
    (1, contract.M45_RECORDER_IMAGE), (2, contract.HIL6E_RECORDER_IMAGE), (3, contract.HIL6E_V3_IMAGE),
])
def test_timed_preview_uses_shared_profile(monkeypatch, tmp_path, capsys, option, version, digest):
    from uuid import uuid4
    from test_timed_safe_pilot import runner

    monkeypatch.setattr(runner.firmware, "local_pilot_images", lambda *a, **kw: [{"sha256": digest}])
    monkeypatch.setattr(runner, "invoke", lambda *a, **kw: pytest.fail("dispatched during preview"))
    assert runner.main(["--dry-run", "--pi-host", "offline.invalid", "--run-id", str(uuid4()),
                        "--output-root", str(tmp_path), "--" + option + "-candidate", "a"*40]) == 0
    preview = json.loads(capsys.readouterr().out)
    assert preview["candidate_waits_for_idle_status"] is (version >= 2)
    assert preview["recovery_reserve_s"] == 600
    assert preview["cp2102_capture"] is True
    assert preview["recorder_version"] == version
    assert preview["sequence"][0] == "candidate SAFE"
    assert preview["sequence"][-1] == "release SAFE"


@pytest.mark.parametrize("action", ["safe-pilot", "attended-2104", *contract.APP_PRESSURE])
@pytest.mark.parametrize("image", [contract.HIL6E_RECORDER_IMAGE, contract.HIL6E_V3_IMAGE])
@pytest.mark.parametrize("damage", ["missing", "late", "changed-run", "different-image", "swap", "wrong-role", "corrupt"])
def test_expected_startup_cannot_be_downgraded(action, damage, image):
    service = action == "safe-pilot"
    key = "production_service" if service else action.replace("-", "_")
    stage = dict(role="candidate-1", artifact_sha256=image, collector_evidence={"sha256": "abc"},
                 safe_validation=dict(profile="SAFE", status="passed", result_count=30, report_sha256="abc"))
    bind_startup(stage, RUN)
    remote = {"stages": [stage], key: {"prior_run_id": RUN}}
    assert contract.campaign_startup(remote, action, image, production_service=service) == {
        "passive_startup": stage["passive_startup"]["details"]}
    if damage == "missing":
        del stage["passive_startup"]
    elif damage == "late":
        stage["passive_startup"]["details"]["wait_us"] = 1_000_000
    elif damage == "changed-run":
        remote[key]["prior_run_id"] += 1
    elif damage == "different-image":
        stage["artifact_sha256"] = contract.M45_RECORDER_IMAGE
    elif damage == "swap":
        stage["artifact_sha256"] = (contract.HIL6E_V3_IMAGE if image == contract.HIL6E_RECORDER_IMAGE
                                    else contract.HIL6E_RECORDER_IMAGE)
    elif damage == "wrong-role":
        stage["role"] = "released-restore"
    else:
        stage["collector_evidence"]["sha256"] = "other"
    with pytest.raises(ValueError):
        contract.campaign_startup(remote, action, image, production_service=service)
