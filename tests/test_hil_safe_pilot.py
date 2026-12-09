"""Run the Windows supervisor, Pi owner and DFU CLI against fake USB/GPIO/UART."""

from contextlib import redirect_stdout
from datetime import datetime, timedelta, timezone
import hashlib
import io
import json
from pathlib import Path
import subprocess
import time
from uuid import uuid4

import pytest

import dfu_update
from tools import lc001_bench, lc001_restore_dfu as wired
from tools import pi_hil_session as control
from test_hil_crash_retest import OfflinePrinter, firmware


A, B = "a" * 40, "b" * 40
DEVICE = ("012345ABCDEF", "1-1.2")
OTHER = ("112345ABCDEF", "1-1.3")
contract = firmware.pilot_contract


class WiredTarget:
    """Only USB/GPIO and the two dfu-util transfers are simulated."""

    def __init__(self, printer):
        self.printer = printer
        self.image = printer.release
        self.devnum = 15
        self.readbacks = []
        self.visible = False

    def entries(self):
        if not self.visible:
            return []
        changed = self.printer.fault if self.stage == "candidate-2" else None
        port = "3-2" if changed == "wrong-port" else wired.PORT
        entry = self.printer.root / "usb" / port
        entry.mkdir(parents=True, exist_ok=True)
        fields = {"serial": "OTHER" if changed == "wrong-descriptor" else wired.SERIAL,
                  "busnum": "3", "devnum": str(self.devnum), "bcdDevice": "2201" if changed == "wrong-revision" else "2200"}
        for field, value in fields.items():
            (entry / field).write_text(value)
        return [entry, entry.parent / "3-4"] if changed == "multiple" else [entry]

    def enumerate(self, **kwargs):
        if self.stage == "candidate-2" and self.printer.fault == "missing":
            raise TimeoutError("ROM did not enumerate")
        self.visible = True
        self.devnum += 1

    def run_dfu(self, cmd, **kwargs):
        assert cmd[1:9] == ["-d", ",0483:df11", "--path", wired.PORT, "-S", wired.SERIAL,
                             "--devnum", str(self.devnum)]
        failure = self.printer.fault if self.stage == "candidate-2" else None
        if "-U" in cmd:
            assert cmd[9:12] == ["-a", "0", "-s"]
            count = int(cmd[12].split(":")[1])
            assert cmd[12] == f"0x08000000:{count}" and kwargs["check"] and kwargs["timeout"] > 0
            if failure == "read-error":
                raise subprocess.CalledProcessError(1, cmd)
            image = self.image[:count]
            if failure == "changed-image" or self.printer.fault == "foreign-release":
                image = bytes([image[0] ^ 1]) + image[1:]
            if failure == "short-read":
                image = image[:-1]
            Path(cmd[-1]).write_bytes(image)
            self.readbacks.append(image)
            if failure == "revoked-during-read":
                control.hil_request_close(self.printer.root / "control", self.printer.last_request["windows_transaction_id"])
            if failure == "swap-during-read":
                self.devnum += 1
        else:
            assert cmd[9:-1] == ["-a", "0", "-s", "0x08000000:leave", "-D"]
            if failure == "swap-at-write":
                self.devnum += 1  # The simulated kernel assigned the replacement a new address.
            if int(cmd[8]) != self.devnum:
                return subprocess.CompletedProcess(cmd, 1)
            self.printer.downloads.append(cmd)
            self.image = Path(cmd[-1]).read_bytes()
            self.visible = False
        return subprocess.CompletedProcess(cmd, 0)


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
        self.uart_retests = []
        self.fault = None
        self.usb = WiredTarget(self)
        self.worker["HIL_PRODUCTION_CHECKOUT"] = self.prod
        self.worker["git_text"] = lambda repo, cmd, *args: args[0] if cmd == "merge-base" else "" if cmd == "diff" else "e" * 40
        for name in contract.PILOT_GUARD_FILES:
            dest = self.prod / name
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes((firmware.REPO_ROOT / name).read_bytes())
        patch.setattr(firmware, "local_pilot_images", lambda commits, tag, head, **scope:
                      contract.pilot_images(commits, self.images.__getitem__, self.release, **scope))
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
        if args[1:2] == ["-u"] and Path(args[2]).name == "run_selftest.py":
            assert "LABCRAFT_DFU_PERMIT" not in kwargs["env"] and "--checkpoint-reset" in args
            assert args[args.index("--profile") + 1] == "SAFE" and "bash" not in args
            out = Path(args[args.index("--out") + 1])
            raw = json.loads((out.parent.parent / "candidate-1/safe-report.json").read_bytes())
            if "--socket6-config" in args:
                assert self.last_request["socket6_id"] and out.parent.name == "socket6-config"
                raw["results"] = sorted((r for r in raw["results"] if r["test_id"] in (1006, 1041)),
                                        key=lambda r: r["test_id"])
                metrics = dict(io=0x21000001, orig=193, test=449, end=193, c0=254, c1=255,
                               c2=0, restore=1, irq=1, diag=0, edges=0)
                if self.fault in metrics:
                    metrics[self.fault] ^= 1
                raw["results"].append(dict(test_id=1096, name="socket6_tmc2209_config",
                                           metrics=metrics, **{"pass": True}))
                raw["summary"] = dict(total=3, passed=3, failed=0)
            if "--pressure-freshness-suite" in args:
                assert out.name == "pressure-report.json" and self.last_request["pressure_freshness_id"]
                raw["results"] = sorted((r for r in raw["results"] if r["test_id"] in (1006, 1041)),
                                        key=lambda r: r["test_id"])
                for i, name in enumerate(("pressure_nack_print", "pressure_nack_refuel", "pressure_silence_print",
                                          "pressure_silence_refuel", "pressure_round_robin")):
                    metrics = dict(ch=i % 2, pre=100, new=140, age=8, deny=0, pair=0, ok=1)
                    if i < 2:
                        metrics.update(post=100, reads=1, rec=1, err=4, ms=20)
                    elif i < 4:
                        metrics.update(age=22, other=1)
                    else:
                        metrics = dict(window=1001, pn=94, rn=94, pmax=13, rmax=13, plate=0, rlate=0, pair=2)
                    raw["results"].append(dict(test_id=1050+i, name=name, metrics=metrics,
                                               **{"pass": True}))
                raw["summary"] = dict(total=7, passed=7, failed=0)
                if self.fault == "stale-admitted":
                    raw["results"][2]["metrics"]["deny"] = 1
                if self.fault == "missing-freshness-row":
                    raw["results"].pop()
            self.uart_retests.append(self.usb.image)
            if self.fault != "stale-run":
                raw["run_id"] += 100
            for item in raw["host_checks"]:
                item["details"]["run_id"] = raw["run_id"]
            raw["startup_reset_report"] = None
            if self.fault == "retest-reboot":
                next(r for r in raw["results"] if r["test_id"] == 1041)["metrics"]["boot"] += 1
            if self.fault == "retest-wrong-build":
                next(r for r in raw["results"] if r["test_id"] == 1006)["metrics"]["build_epoch"] = contract.pilot_build_stamp(self.corrected)
            if self.fault == "retest-teardown":
                raw["host_checks"][-1]["pass"] = False
            out.write_text(json.dumps(raw))
            return subprocess.CompletedProcess(args, 0, "simulated SAFE UART", "")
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
            if self.last_request.get("pilot_target_policy") == contract.LC001_WIRED_POLICY:
                self.usb.stage = stage
                if self.fault == "already-in-rom":
                    self.usb.visible = True
                patch.setattr(lc001_bench, "rom_entries", self.usb.entries)
                patch.setattr(dfu_update, "_wait_for_dfu", self.usb.enumerate)
                patch.setattr(dfu_update.subprocess, "run", self.usb.run_dfu)
            try:
                dfu_update.main(["--bin", str(binary), "--timeout", "20"])
            except SystemExit as exc:
                assert exc.code == 2
                return subprocess.CompletedProcess(args, 3, "DFU refused or failed", "")
        result = super().run_command(args, **kwargs)
        raw = json.loads(report.read_bytes())
        if raw["results"]:
            next(row for row in raw["results"] if row["test_id"] == 1041).update(
                name="crash_record_retained_safe", metrics={"boot": len(self.downloads)})
            build = next(row for row in raw["results"] if row["test_id"] == 1006)
            stamp = contract.pilot_build_stamp(binary.read_bytes())
            if self.fault == "wrong-build" and stage == "candidate-2":
                stamp = contract.pilot_build_stamp(self.first)
            build.update(name="fw_build_info", metrics={"version_len": 20, "build_epoch": stamp})
            report.write_text(json.dumps(raw), encoding="utf-8")
        return result

    def pilot(self, *extra):
        expiry = getattr(self, "grant_expiry", None) or (datetime.now(timezone.utc) + timedelta(minutes=40)).isoformat()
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


@pytest.fixture
def bench(pilot, monkeypatch):
    pilot.tag = "v1.3.1"
    policy = (firmware.REPO_ROOT / "tools/lc001_bench.py").read_bytes()
    monkeypatch.setattr(firmware, "_git_bytes", lambda *args: policy)
    monkeypatch.setitem(pilot.worker, "LC001_MACHINE_UUID", pilot.uuid)
    monkeypatch.setattr(contract, "LC001_MACHINE_UUID", pilot.uuid)
    events, nodes = [], []
    def custody(request, action):
        events.append(action)
        return {"elapsed_ms": 1, "result": {"restored": action == "leave"}}
    monkeypatch.setitem(pilot.worker, "bench_control", custody)
    monkeypatch.setattr(lc001_bench, "verify_download_node", lambda entry: nodes.append(entry.name))
    (pilot.prod / "tools/pi_hil_session.py").unlink()  # old installed release
    return events, nodes


def test_timed_pilot_cannot_reclaim_pi_receipt(pilot, bench):
    key = str(uuid4())
    code, path, result = pilot.pilot("--bench-mode", "--timed-pilot-id", key)
    assert code == 0 and result["transaction_id"] == key
    original = pilot.last_request.copy()
    assert original["timed_pilot_id"] == key and len(pilot.downloads) == 4
    receipt = control.hil_lookup(pilot.root / "control", key)
    verify = pilot.worker["verify_timed_journal"]
    verify(receipt)
    for change in ({"state": "open"}, {"requests": receipt["requests"][:-1]}):
        with pytest.raises(RuntimeError, match="four completed"):
            verify({**receipt, **change})
    with pytest.raises(RuntimeError, match="already claimed"):
        pilot.dispatch(request=original)
    for change in ({"timed_pilot_id": str(uuid4())}, {"timed_pilot_id": "bad"},
                   {"bench_mode": False}, {"comparison_leg": 3}, {"recovery_of": key}):
        with pytest.raises(ValueError):
            pilot.dispatch(request={**original, **change})
    for flag in ("--status-of", "--close-of"):
        assert firmware.main(["--pi-host", "offline.invalid", flag, str(path)]) == 0
    assert len(pilot.downloads) == 4


def test_bench_session_checks_each_kernel_device_before_download(pilot, bench):
    events, nodes = bench
    code, _, result = pilot.pilot("--bench-mode")
    remote = result["remote_roundtrip"]
    assert code == 0, remote
    assert nodes == [wired.PORT] * 8 and events == ["enter"] + ["status"] * 5 + ["leave"]
    assert remote["bench_exit"]["elapsed_ms"] == 1 and remote["final_evidence_verified"]
    assert pilot.usb.readbacks == [pilot.release, pilot.first, pilot.corrected, pilot.first]
    assert pilot.dispatched == [pilot.first, pilot.corrected, pilot.first, pilot.release]
    for number, (stage, previous) in enumerate(zip(remote["stages"], pilot.usb.readbacks, strict=True), 16):
        assert stage["rom_identity"] == dict(serial=wired.SERIAL, usb_path=wired.PORT, devnum=number,
                                             policy=contract.LC001_WIRED_POLICY,
                                             predecessor_sha256=hashlib.sha256(previous).hexdigest())
        assert stage["safe_validation"]["result_count"] == 30
    assert pilot.dispatch(request=pilot.last_request)["stages"] == remote["stages"]
    assert len(pilot.downloads) == 4


CAMPAIGN = "8dba7eb1-7a09-4660-90f7-12c98d642dbc"


@pytest.fixture
def optimized(pilot, bench, monkeypatch):
    code, _, result = pilot.pilot("--bench-mode")
    assert code == 0
    reference = result["remote_roundtrip"]
    monkeypatch.setitem(pilot.worker, "LC001_OPTIMIZED_SESSION", reference["transaction_id"])
    monkeypatch.setitem(pilot.worker, "LC001_OPTIMIZED_REPORT_SHA", reference["report_sha256"])
    pilot.dispatched.clear()
    pilot.downloads.clear()
    return reference


def comparison_leg(pilot, number):
    if not hasattr(pilot, "grant_expiry"):
        pilot.grant_expiry = (datetime.now(timezone.utc) + timedelta(minutes=40)).isoformat()
    return pilot.pilot("--bench-mode", "--comparison-id", CAMPAIGN, "--comparison-leg", str(number))


@pytest.mark.parametrize("fault", [None, "retest-reboot", "stale-run", "retest-wrong-build", "retest-teardown"])
def test_three_independent_roundtrips_and_uart_only_retest(pilot, optimized, fault):
    pilot.fault = fault
    for leg in (1, 2, 3):
        code, _, result = comparison_leg(pilot, leg)
        remote = result["remote_roundtrip"]
        assert code == (2 if leg == 3 and fault else 0), remote
        assert remote["final_evidence_verified"] and remote["bench_exit"]["result"]["restored"]
        assert result["transaction_id"] == contract.comparison_session(CAMPAIGN, leg)
        assert [s["status"] for s in remote["stages"]] == ["passed", "passed"]
        assert len(pilot.downloads) == 2 * leg
    assert pilot.dispatched == [pilot.first, pilot.release, pilot.corrected, pilot.release, pilot.first, pilot.release]
    assert pilot.uart_retests == [pilot.first]
    test = remote["same_image_retest"]
    if fault:
        assert test["status"] == "failed"
    else:
        assert test["flash_count"] == 0 and test["mcu_boot_count"] == 5 and test["elapsed_ms"] >= test["duration_ms"]
        assert test["status"] == "passed" and test["safe_validation"]["result_count"] == 30
    again = pilot.dispatch(request=pilot.last_request)
    assert again["same_image_retest"] == test and len(pilot.downloads) == 6 and len(pilot.uart_retests) == 1


def test_comparison_prevents_skipped_legs_scope_drift_and_revocation_between_legs(pilot, optimized):
    assert comparison_leg(pilot, 1)[0] == 0
    first = pilot.last_request.copy()
    def next_leg(number, **changes):
        return dict(first, windows_transaction_id=contract.comparison_session(CAMPAIGN, number),
                    comparison_leg=number, **changes)
    with pytest.raises(RuntimeError, match="Previous comparison"):
        pilot.dispatch(request=next_leg(3))
    with pytest.raises(RuntimeError, match="Previous comparison"):
        pilot.dispatch(request=next_leg(2, operator="different"))
    control.hil_request_close(pilot.root / "control", first["windows_transaction_id"])
    with pytest.raises(RuntimeError, match="revoked"):
        pilot.dispatch(request=next_leg(2))
    assert len(pilot.downloads) == 2 and not pilot.uart_retests


def test_comparison_refuses_changed_optimized_evidence_before_any_flash(pilot, optimized):
    Path(optimized["report_path"]).write_bytes(b"unverified baseline")
    code, _, result = comparison_leg(pilot, 1)
    assert code == 1 and "evidence changed" in result["failure"]
    assert not pilot.downloads


@pytest.mark.parametrize("fault", ["foreign-release", "wrong-port", "wrong-descriptor", "wrong-revision", "multiple",
                                   "missing", "changed-image", "short-read", "read-error", "swap-during-read", "swap-at-write"])
def test_changed_wired_target_stops_before_another_download_or_rollback(pilot, bench, fault):
    pilot.fault = fault
    code, _, result = pilot.pilot("--bench-mode")
    remote = result["remote_roundtrip"]
    assert code == 2 and remote["final_firmware_role"] == "recovery-required"
    assert "LC-001 target lost" in remote["stages"][-1]["error"]
    assert pilot.dispatched == ([] if fault == "foreign-release" else [pilot.first])
    assert len(pilot.downloads) == len(pilot.dispatched)
    assert "leave" not in bench[0]


def test_wired_bench_refuses_unqualified_usb_access(pilot, bench, monkeypatch):
    def refuse(entry):
        raise RuntimeError("Unexpected ROM access")
    monkeypatch.setattr(lc001_bench, "verify_download_node", refuse)
    code, _, result = pilot.pilot("--bench-mode")
    assert code == 2 and not pilot.downloads and not pilot.usb.readbacks and "leave" not in bench[0]
    assert "Unexpected ROM access" in result["remote_roundtrip"]["stages"][-1]["error"]


def test_wired_bench_reads_crashed_candidate_before_corrected_candidate(pilot, bench):
    pilot.broken = pilot.first
    code, _, result = pilot.pilot("--bench-mode")
    assert code == 2 and result["remote_roundtrip"]["final_evidence_verified"]
    assert pilot.usb.readbacks == [pilot.release, pilot.first, pilot.corrected]
    assert pilot.dispatched == [pilot.first, pilot.corrected, pilot.release]
    assert result["fault_to_corrected_safe_ms"] >= 0


def test_revoking_wired_grant_during_readback_only_permits_release(pilot, bench):
    pilot.fault = "revoked-during-read"
    code, _, result = pilot.pilot("--bench-mode")
    assert code == 2 and pilot.dispatched == [pilot.first, pilot.release]
    assert pilot.usb.readbacks == [pilot.release, pilot.first, pilot.first]
    assert len(pilot.downloads) == 2 and bench[0][-1] == "leave"
    assert result["remote_roundtrip"]["final_evidence_verified"]


@pytest.mark.parametrize("field,wrong", [("machine_uuid", "different-machine"), ("released_tag", "v1.0"),
                                         ("pilot_target_policy", None), ("bench_mode", False)])
def test_wired_target_policy_requires_exact_grant(pilot, field, wrong):
    grant = {"action": "safe-pilot", "bench_mode": True, "pilot_target_policy": contract.LC001_WIRED_POLICY,
             "machine_uuid": contract.LC001_MACHINE_UUID, "released_tag": "v1.3.1", "operator": "attending operator",
             "pilot_candidates": contract.pilot_images([A, B], pilot.images.__getitem__, pilot.release)}
    grant[field] = wrong
    with pytest.raises(ValueError, match="LC-001"):
        pilot.worker["session_grant"](grant)


def test_attended_release_recovers_only_the_original_undownloaded_candidate(pilot, monkeypatch):
    from tools import lc001_bench
    pilot.tag = "v1.3.1"
    monkeypatch.setitem(pilot.worker, "LC001_MACHINE_UUID", pilot.uuid)
    monkeypatch.setattr(contract, "LC001_MACHINE_UUID", pilot.uuid)
    monkeypatch.setattr(firmware, "_git_text", lambda *unused: pilot.commit)
    def local_blob(repo, spec):
        name = spec.split(":", 1)[1]
        if name == "tools/lc001_restore_dfu.py":
            # This stub stands in for git show, which returns the LF blob on Windows too.
            return (firmware.REPO_ROOT / name).read_text(encoding="utf-8").encode("utf-8")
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
    (tmp_path / DEVICE[1] / "serial").write_text(wired.SERIAL)
    with pytest.raises(RuntimeError, match="Invalid STM32 ROM serial"):
        dfu_update._rom_devices(tmp_path)


@pytest.mark.parametrize("fault,success", [(None, True), ("stale-admitted", False),
    ("missing-freshness-row", False), ("retest-reboot", False), ("retest-teardown", False)])
def test_pressure_session_one_image_then_count_only_probe_then_release(pilot, bench, fault, success):
    key = str(uuid4())
    expiry = (datetime.now(timezone.utc) + timedelta(minutes=40)).isoformat()
    pilot.fault = fault
    code, _, report = pilot.attempt("--action", "safe-pilot", "--candidate-commit", pilot.commit,
        "--bench-mode", "--execute", "--pilot-machine-uuid", pilot.uuid, "--pilot-expires-utc", expiry,
        "--pressure-freshness-id", key)
    remote = report["remote_roundtrip"]
    assert (code == 0) == success, remote
    assert (remote["pressure_freshness"]["status"] == "passed") == success
    assert pilot.dispatched == [pilot.corrected, pilot.release] and pilot.uart_retests == [pilot.corrected]
    assert len(pilot.downloads) == 2 and bench[0][-1] == "leave" and remote["final_evidence_verified"]
    assert [s["safe_validation"]["result_count"] for s in remote["stages"]] == [30, 30]
    grant = pilot.worker["session_grant"]
    original = pilot.last_request
    assert grant(original)["max_attempts"] == 1
    with pytest.raises(RuntimeError, match="already claimed"):
        pilot.dispatch(request=original)
    for change in ({"pressure_freshness_id": str(uuid4())}, {"bench_mode": False}, {"comparison_leg": 1},
                   {"expected_commit": A}, {"development_artifact_sha256": "0"*64}):
        with pytest.raises(ValueError):
            grant(dict(original, **change))


@pytest.mark.parametrize("fault", [None, "io", "c1", "end", "irq", "diag", "edges", "retest-reboot", "retest-teardown"])
def test_socket6_attended_configuration_and_release(pilot, bench, monkeypatch, fault):
    from hashlib import sha256
    key = str(uuid4())
    digest = sha256(pilot.corrected).hexdigest()
    monkeypatch.setattr(contract, "SOCKET6_IMAGE", digest)
    monkeypatch.setitem(pilot.worker, "SOCKET6_IMAGE", digest)
    monkeypatch.setitem(pilot.worker, "LC001_UART", str(pilot.port))
    pilot.fault = fault
    expiry = (datetime.now(timezone.utc) + timedelta(minutes=40)).isoformat()
    code, _, report = pilot.attempt("--action", "safe-pilot", "--candidate-commit", pilot.commit,
        "--bench-mode", "--execute", "--pilot-machine-uuid", pilot.uuid, "--pilot-expires-utc", expiry,
        "--socket6-id", key, "--attended-confirmation", contract.SOCKET6_CONFIRMATION)
    remote = report["remote_roundtrip"]
    assert (code == 0) == (fault is None), remote
    assert (remote["socket6_config"]["status"] == "passed") == (fault is None)
    assert [s["safe_validation"]["result_count"] for s in remote["stages"]] == [30, 30]
    assert pilot.dispatched == [pilot.corrected, pilot.release] and pilot.uart_retests == [pilot.corrected]
    assert remote["final_evidence_verified"] and bench[0][-1] == "leave"
    grant = pilot.worker["session_grant"]
    original = pilot.last_request
    assert grant(original)["max_attempts"] == 1
    with pytest.raises(RuntimeError, match="already claimed"):
        pilot.dispatch(request=original)
    for change in ({"development_artifact_sha256": "0" * 64}, {"attended_confirmation": ""},
                   {"pressure_freshness_id": key}, {"comparison_leg": 2}, {"port": "/dev/other"}):
        with pytest.raises(ValueError):
            grant(dict(original, **change))
