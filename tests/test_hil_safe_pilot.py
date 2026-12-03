"""Run the Windows supervisor, Pi owner and DFU CLI against fake USB/GPIO/UART."""

from contextlib import redirect_stdout
from datetime import datetime, timedelta, timezone
import io
import json
from pathlib import Path
import subprocess
import time

import pytest

import dfu_update
from tools import pi_hil_session as control
from test_hil_crash_retest import OfflinePrinter, firmware


A, B = "a" * 40, "b" * 40
DEVICE = ("012345ABCDEF", "1-1.2")
OTHER = ("112345ABCDEF", "1-1.3")
contract = firmware.pilot_contract


class PilotPrinter(OfflinePrinter):
    release = b"release\x00Dec  3 2026 11:00:00\x00"
    first = b"candidate A\x00Dec  3 2026 11:00:01\x00"
    corrected = b"candidate B\x00Dec  3 2026 11:00:02\x00"

    def __init__(self, root, patch):
        super().__init__(root, patch)
        self.candidate = self.corrected
        self.images = {A: self.first, B: self.corrected}
        self.downloads = []
        self.permits = []
        self.fault = None
        self.worker["HIL_PRODUCTION_CHECKOUT"] = self.prod
        self.worker["git_text"] = lambda repo, cmd, *args: args[0] if cmd == "merge-base" else "" if cmd == "diff" else "e" * 40
        for name in contract.PILOT_GUARD_FILES:
            dest = self.prod / name
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes((firmware.REPO_ROOT / name).read_bytes())
        patch.setattr(firmware, "local_pilot_images", lambda commits, tag, head:
                      contract.pilot_images(commits, self.images.__getitem__, self.release))
        patch.setattr(control, "hil_is_printer_host", lambda: True)
        patch.setattr(control, "hil_control_root", lambda: self.root / "control")
        patch.setattr(control, "hil_boot_id", lambda: "test-boot")
        patch.setattr(control, "hil_clock", time.monotonic)

    def git_bytes(self, repo, spec):
        revision, name = spec.split(":", 1)
        if repo == self.dev:
            if name == self.artifact:
                return self.images[revision]
            return (firmware.REPO_ROOT / name).read_bytes()
        return super().git_bytes(repo, spec)

    def run_command(self, args, **kwargs):
        if args[:3] == ["/usr/bin/setpriv", "--no-new-privs", "--"]:
            assert kwargs["env"]["LABCRAFT_LC001_BENCH"] == "1"
            args = args[3:]
        if args[0] != "bash" or "runner" not in Path(args[1]).parts:
            return super().run_command(args, **kwargs)
        binary = Path(args[args.index("--bin") + 1])
        report = Path(args[args.index("--report") + 1])
        stage = report.parent.name
        token = kwargs["env"]["LABCRAFT_DFU_PERMIT"]
        self.permits.append((token, binary))
        pre, post = [], [DEVICE]
        if self.fault == "changed-board" and stage == "candidate-2":
            post = [OTHER]
        if self.fault == "ambiguous" and stage == "candidate-1":
            post = [DEVICE, OTHER]
        if self.fault == "already-in-rom" and stage == "candidate-1":
            pre = [DEVICE]
        if self.fault == "download-error" and stage == "released-restore":
            pre = [DEVICE]
        usb = iter([pre, post])
        with self.monkeypatch.context() as patch, redirect_stdout(io.StringIO()):
            patch.setenv("LABCRAFT_DFU_PERMIT", token)
            if kwargs["env"].get("LABCRAFT_LC001_BENCH"):
                patch.setenv("LABCRAFT_LC001_BENCH", "1")
            patch.setattr(dfu_update, "_rom_devices", lambda: next(usb))
            def enumerate_device(**kwargs):
                if stage == "candidate-1" and self.fault == "revoked":
                    control.hil_request_close(self.root / "control", report.parent.parent.name)
                if stage == "candidate-1" and self.fault == "changed-artifact":
                    binary.write_bytes(b"replaced after GPIO")
            patch.setattr(dfu_update, "_wait_for_dfu", enumerate_device)
            patch.setattr(dfu_update.BootReset, "__enter__", lambda self: self)
            patch.setattr(dfu_update.BootReset, "set_boot_enabled", lambda *args: None)
            patch.setattr(dfu_update.BootReset, "pulse_reset", lambda *args, **kwargs: None)
            patch.setattr(dfu_update.time, "sleep", lambda seconds: None)
            patch.setattr(dfu_update, "DFU_UTIL", "fake-dfu-util")
            patch.setattr(dfu_update.shutil, "which", lambda name: "fake-dfu-util")
            def download(cmd, **kwargs):
                self.downloads.append(list(cmd))
                failed = self.fault == "download-error" and stage == "candidate-1"
                return subprocess.CompletedProcess(cmd, int(failed))
            patch.setattr(dfu_update.subprocess, "run", download)
            try:
                dfu_update.main(["--bin", str(binary), "--timeout", "20"])
            except SystemExit as exc:
                assert exc.code == 2
                return subprocess.CompletedProcess(args, 3, "DFU refused or failed", "")
        result = super().run_command(args, **kwargs)
        raw = json.loads(report.read_bytes())
        if raw["results"]:
            build = next(row for row in raw["results"] if row["test_id"] == 1006)
            stamp = contract.pilot_build_stamp(binary.read_bytes())
            if self.fault == "wrong-build" and stage == "candidate-2":
                stamp = contract.pilot_build_stamp(self.first)
            build.update(name="fw_build_info", metrics={"version_len": 20, "build_epoch": stamp})
            report.write_text(json.dumps(raw), encoding="utf-8")
        return result

    def pilot(self, *extra):
        expiry = (datetime.now(timezone.utc) + timedelta(minutes=40)).isoformat()
        return self.attempt("--action", "safe-pilot", "--candidate-commit", A, "--candidate-commit", B,
                            "--execute", "--pilot-expires-utc", expiry, "--pilot-machine-uuid", self.uuid, *extra)


@pytest.fixture
def pilot(tmp_path, monkeypatch):
    printer = PilotPrinter(tmp_path, monkeypatch)
    assert printer.attempt()[0] == 0  # Establish a real released-state transition in the fake store.
    printer.dispatched.clear()
    return printer


def test_one_grant_targets_each_download_and_verifies_each_running_build(pilot, monkeypatch):
    code, path, result = pilot.pilot()
    remote = result["remote_roundtrip"]
    assert code == 0, remote
    assert pilot.dispatched == [pilot.first, pilot.corrected, pilot.first, pilot.release]
    for cmd, stage, image in zip(pilot.downloads, remote["stages"], pilot.dispatched, strict=True):
        assert cmd[1:] == ["-d", ",0483:df11", "--path", DEVICE[1], "-S", DEVICE[0],
                           "-a", "0", "-s", "0x08000000:leave", "-D", stage["artifact_path"]]
        assert stage["rom_identity"] == dict(serial=DEVICE[0], usb_path=DEVICE[1])
        assert stage["live_build_stamp"] == contract.pilot_build_stamp(image)
        assert stage["safe_validation"]["result_count"] == 30
    assert remote["final_firmware_role"] == "released" and remote["final_evidence_verified"]
    original = pilot.last_request
    assert pilot.dispatch(request=original)["stages"] == remote["stages"]
    for flag in ("--status-of", "--close-of"):
        assert firmware.main(["--pi-host", "offline.invalid", flag, str(path)]) == 0
    assert len(pilot.downloads) == 4
    for token, image in pilot.permits:
        assert token not in path.read_text() and token not in json.dumps(remote)
        monkeypatch.setenv("LABCRAFT_DFU_PERMIT", token)
        with pytest.raises(control.HilMachineBusy):
            with control.hil_dfu_access(image):
                pytest.fail("replayed token")


@pytest.mark.parametrize("bad_usb", [False, True])
def test_bench_session_checks_each_kernel_device_before_download(pilot, monkeypatch, bad_usb):
    from tools import lc001_bench
    policy = (firmware.REPO_ROOT / "tools/lc001_bench.py").read_bytes()
    monkeypatch.setattr(firmware, "_git_bytes", lambda *args: policy)
    monkeypatch.setitem(pilot.worker, "LC001_MACHINE_UUID", pilot.uuid)
    events, nodes = [], []
    def custody(request, action):
        events.append(action)
        return {"elapsed_ms": 1}
    def usb(entry):
        nodes.append(entry.name)
        if bad_usb:
            raise RuntimeError("Unexpected ROM access")
    monkeypatch.setitem(pilot.worker, "bench_control", custody)
    monkeypatch.setattr(lc001_bench, "verify_download_node", usb)
    (pilot.prod / "tools/pi_hil_session.py").unlink()  # old installed release
    code, _, result = pilot.pilot("--bench-mode")
    if bad_usb:
        assert code == 2 and nodes == [DEVICE[1]] and not pilot.downloads
        assert "leave" not in events
    else:
        assert code == 0 and nodes == [DEVICE[1]] * 4
        assert events == ["enter"] + ["status"] * 5 + ["leave"]
        assert result["remote_roundtrip"]["bench_exit"]["elapsed_ms"] == 1


def test_attended_release_recovers_only_the_original_undownloaded_candidate(pilot, monkeypatch):
    from tools import lc001_bench
    pilot.tag = "v1.3.1"
    monkeypatch.setitem(pilot.worker, "LC001_MACHINE_UUID", pilot.uuid)
    monkeypatch.setattr(contract, "LC001_MACHINE_UUID", pilot.uuid)
    monkeypatch.setattr(firmware, "_git_text", lambda *unused: pilot.commit)
    def local_blob(repo, spec):
        name = spec.split(":", 1)[1]
        return pilot.candidate if name == pilot.artifact else (firmware.REPO_ROOT / name).read_bytes()
    monkeypatch.setattr(firmware, "_git_bytes", local_blob)
    monkeypatch.setattr(lc001_bench, "verify_download_node", lambda entry: None)
    events = []
    def bench(request, action):
        events.append((action, request.get("recovery_of") or request["windows_transaction_id"]))
        return {"elapsed_ms": 1}
    monkeypatch.setitem(pilot.worker, "bench_control", bench)
    pilot.fault = "already-in-rom"
    code, original, failed = pilot.pilot("--bench-mode")
    assert code == 2 and not pilot.downloads
    pilot.fault = None
    expiry = (datetime.now(timezone.utc) + timedelta(minutes=40)).isoformat()
    code, _, result = pilot.attempt("--action", "restore-released", "--bench-mode", "--recovery-of", str(original),
                                    "--pilot-expires-utc", expiry, "--execute")
    assert code == 0, result
    assert events[-1] == ("leave", failed["transaction_id"])
    assert [s["role"] for s in result["remote_roundtrip"]["stages"]] == ["released-restore"]
    assert len(pilot.downloads) == 1 and pilot.dispatched == [pilot.release]
    assert control.hil_lookup(pilot.root / "control", failed["transaction_id"])["state"] == "reconciled"


@pytest.mark.parametrize("fault,downloads,final_role", [
    ("wrong-build", 3, "released"), ("changed-board", 2, "released"),
    ("already-in-rom", 0, "recovery-required"), ("ambiguous", 0, "recovery-required"),
    ("revoked", 0, "recovery-required"), ("changed-artifact", 0, "recovery-required"),
    ("download-error", 2, "released"),
])
def test_failed_identity_or_flash_never_qualifies_candidate(pilot, fault, downloads, final_role):
    pilot.fault = fault
    code, _, result = pilot.pilot()
    remote = result["remote_roundtrip"]
    assert code == 2 and remote["status"] == "failed", remote
    assert len(pilot.downloads) == downloads
    assert remote["final_firmware_role"] == final_role
    assert sum(s["status"] == "passed" for s in remote["stages"][:-1]) == int(fault in ("wrong-build", "changed-board"))
    assert all(cmd[cmd.index("-S") + 1] == DEVICE[0] for cmd in pilot.downloads)


def test_crash_allows_corrected_candidate_and_closes_without_repeating_failed_image(pilot):
    pilot.broken = pilot.first
    code, _, result = pilot.pilot()
    remote = result["remote_roundtrip"]
    assert code == 2 and remote["final_evidence_verified"]
    assert result["fault_to_corrected_safe_ms"] >= 0
    first, corrected, release = remote["stages"]
    assert first["collector_evidence"]["reset_report"] and first["reset_checkpoint"]["sha256"]
    assert corrected["live_build_stamp"] == contract.pilot_build_stamp(pilot.corrected)
    assert release["status"] == "passed"
    assert pilot.dispatched == [pilot.first, pilot.corrected, pilot.release]


@pytest.mark.parametrize("guard", contract.PILOT_GUARD_FILES)
def test_stale_deployed_writer_refuses_before_reset_or_state_change(pilot, guard):
    before = pilot.state.read_bytes()
    (pilot.prod / guard).write_text("# old deployment")
    code, _, result = pilot.pilot()
    remote = result["remote_roundtrip"]
    assert code == 2 and guard in remote["failure"]
    assert pilot.state.read_bytes() == before and not pilot.permits and not pilot.downloads


def test_read_only_inventory_reports_each_deployed_writer(pilot, monkeypatch, capsys):
    monkeypatch.setattr(firmware, "_git_bytes", lambda repo, spec:
                        (firmware.REPO_ROOT / spec.split(":", 1)[1]).read_bytes())
    args = ["--pi-host", "offline.invalid", "--action", "pilot-lock-status"]
    capsys.readouterr()
    assert firmware.main(args) == 0
    rows = json.loads(capsys.readouterr().out)["files"]
    assert set(rows) == set(contract.PILOT_GUARD_FILES) and all(row["matches"] for row in rows.values())
    (pilot.prod / "FreeRTOS-interface/dfu_update.py").unlink()
    assert firmware.main(args) == 2
    assert json.loads(capsys.readouterr().out)["files"]["FreeRTOS-interface/dfu_update.py"]["installed"] is None
    assert not pilot.permits and not pilot.downloads


def test_wrong_granted_machine_refused_on_windows(pilot, monkeypatch):
    inventory = pilot.inventory()
    inventory["development_machine_data"]["selected"]["machine_uuid"] = "a23695bd-f314-436c-bf53-1deed1301533"
    monkeypatch.setattr(firmware.workflow, "collect_remote_state", lambda **kwargs: inventory)
    code, _, result = pilot.pilot()
    assert code == 1 and "machine UUID" in result["failure"]
    assert not pilot.permits


@pytest.mark.parametrize("seconds", [-10, 590, 2800])
def test_invalid_deadline_denied(seconds):
    with pytest.raises(ValueError):
        contract.pilot_seconds_left((datetime.now(timezone.utc) + timedelta(seconds=seconds)).isoformat())


def test_build_collisions_and_duplicate_uart_witness_fail():
    with pytest.raises(ValueError, match="distinguishable"):
        contract.pilot_images([A, B], lambda c: PilotPrinter.first, PilotPrinter.release)
    with pytest.raises(ValueError, match="duplicate"):
        contract.pilot_live_stamp({"results": [{"test_id": 1006}] * 2}, "x")


def test_sysfs_rom_identity_uses_usb_device_and_physical_port(tmp_path):
    for port, product, serial in [(DEVICE[1], "df11", DEVICE[0]), ("1-2", "5740", "unrelated")]:
        directory = tmp_path / port
        directory.mkdir()
        for field, value in [("idVendor", "0483"), ("idProduct", product), ("serial", serial)]:
            (directory / field).write_text(value + "\n")
    (tmp_path / "interface-without-device-attributes").mkdir()
    assert dfu_update._rom_devices(tmp_path) == [DEVICE]
    (tmp_path / DEVICE[1] / "serial").write_text("unknown")
    with pytest.raises(RuntimeError, match="Invalid STM32 ROM serial"):
        dfu_update._rom_devices(tmp_path)
