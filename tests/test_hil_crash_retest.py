"""Exercise the two production supervisors without an SSH socket, DFU or UART."""

import base64
from contextlib import redirect_stdout
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time

import pytest

from test_firmware_safe_hil import _safe_report
from test_pi_development_firmware import firmware
from hil_safe_pilot import SafePilotGrant


class OfflinePrinter:
    release = b"released control"
    broken = b"candidate with watchdog fault"
    corrected = b"candidate with fix"
    tag = "v1.0-test"

    def __init__(self, tmp_path, monkeypatch):
        self.root = tmp_path
        self.artifact = firmware.ARTIFACT_RELATIVE_PATH
        self.prod = tmp_path / "protected"
        self.dev = tmp_path / "development"
        self.config = tmp_path / "config.json"
        self.uuid = "5b4592e4-e33a-4395-b17d-0cf649559e05"
        store = tmp_path / "store"
        metadata = store / "machines" / self.uuid / "metadata"
        metadata.mkdir(parents=True, exist_ok=True)
        self.payload = {"machine_id": "OFFLINE", "development_store_id": "test-store",
                        "development_machine_data_root": str(store)}
        (store / "development_store.json").write_text(json.dumps({"store_id": "test-store"}))
        machine = {"machine_id": "OFFLINE", "machine_uuid": self.uuid}
        (store / "active_machine.json").write_text(json.dumps(
            dict(machine, schema_name="labcraft.active_machine", schema_version=2)))
        (metadata / "machine_identity.json").write_text(json.dumps(
            dict(machine, schema_name="labcraft.machine_identity", schema_version=1)))
        self.config.write_text(json.dumps(self.payload), encoding="utf-8")
        self.port = tmp_path / "fake-uart"
        self.port.touch()
        self.state = tmp_path / "workflow" / "state.json"
        self.dispatched = []
        self.conflicts = []
        self.lose_postflight = False
        self.interrupt_after_checkpoint = False
        self.host_failure = None
        self.candidate = self.broken
        for repo, data in [(self.prod, self.release), (self.dev, self.candidate)]:
            path = repo / self.artifact
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        self.worker = {"__name__": "offline_firmware_worker"}
        exec(compile(firmware.REMOTE_FIRMWARE_ROUNDTRIP, "<worker>", "exec"), self.worker)
        self.worker.update(hil_control_root=lambda: self.root / "control", hil_clock=time.monotonic,
                           detached_firmware_session=self.worker["firmware_session"])
        self.worker.update(run=self.run_command, relevant_processes=lambda: [], pi_boot_id=lambda: "test-boot",
                           worktree_state=self.worktree_state, git_bytes=self.git_bytes,
                           git_text=lambda *args: "e" * 40)
        monkeypatch.setattr(firmware, "run_remote_roundtrip", self.dispatch)
        monkeypatch.setattr(firmware.workflow, "collect_remote_state", self.inventory)
        monkeypatch.setattr(firmware.workflow, "collect_local_state", lambda repo: {
            "head": self.commit, "clean": True, "upstream": "origin/test",
            "head_reachable_from_upstream": True,
        })
        monkeypatch.setattr(firmware, "collect_local_artifact_provenance", self.provenance)
        real_which = shutil.which
        monkeypatch.setattr(firmware.shutil, "which", lambda name: "offline-ssh" if name == "ssh" else real_which(name))
        self.monkeypatch = monkeypatch

    @property
    def commit(self):
        return ("a" if self.candidate == self.broken else "b") * 40

    def worktree_state(self, path):
        if path == self.prod:
            return {"head": "e" * 40, "branch": "stable", "status": []}
        assert path == self.dev
        return {"head": self.commit, "branch": None, "status": []}

    def git_bytes(self, repo, spec):
        if spec.endswith(":VERSION"):
            return self.tag.encode()
        if spec.endswith(".json"):
            return json.dumps({"version": self.tag, "tag": self.tag,
                               "requires_firmware": {"artifact": self.artifact}}).encode()
        assert spec.endswith(":" + self.artifact)
        return (repo / self.artifact).read_bytes()

    def provenance(self, repo, *, head, released_tag):
        assert released_tag == self.tag and head == self.commit
        return {"development": {"commit": head, "sha256": hashlib.sha256(self.candidate).hexdigest()},
                "released": {"tag_commit": "e" * 40, "sha256": hashlib.sha256(self.release).hexdigest()}}

    def inventory(self, **kwargs):
        if self.lose_postflight and self.dispatched:
            raise firmware.workflow.WorkflowError("simulated SSH disconnect")
        state = {"valid": False}
        if self.state.exists():
            role = json.loads(self.state.read_bytes())["role"]
            state = {"valid": True, "role": role, "production_ready": role == "released",
                     "sha256": firmware.file_sha256(self.state)}
        return {
            "production_worktree": {**self.worktree_state(self.prod),
                                    "valid": True, "registered": True, "clean": True},
            "development_worktree": {"state": "registered_clean", "head": self.commit, "detached": True},
            "development_machine_data": {"selected": {"valid": True, "machine_id": "OFFLINE",
                                                       "machine_uuid": self.uuid}},
            "firmware_state": state, "shared_python": {"exists": True, "executable": True},
            "workflow_config": {"exists": True, "valid": True, "payload": self.payload},
            "processes": self.conflicts,
        }

    def run_command(self, args, **kwargs):
        if args[0] == "bash":
            assert args[args.index("--profile") + 1] == "SAFE"
            assert "--record-timing" in args
            image = Path(args[args.index("--bin") + 1]).read_bytes()
            report = Path(args[args.index("--report") + 1])
            if image == self.release:
                # The attempted candidate must be sealed before the next reset.
                session = report.parent.parent
                request = session / "request.json"
                if not request.exists() or json.loads(request.read_bytes())["action"] != "restore-released":
                    assert (session / "development" / "stage.json").is_file() or list(session.glob("candidate-*/stage.json"))
            self.dispatched.append(image)
            payload = _safe_report()
            payload["run_id"] = len(self.dispatched)
            payload["startup_reset_report"] = {"boot_count": 12}
            if image == self.release:
                # A prior release can have sticky history and a recovery boot.
                next(row for row in payload["results"] if row["test_id"] == 1041).update(
                    name="crash_record_retained_safe", metrics=dict(boot=12, sticky=1, sticky_ct=10, raw_sr=3))
                payload["startup_reset_report"].update(watchdog_sticky_count=10, watchdog_raw_sr=3,
                                                       recovery_boot=1)
            payload["host_checks"] = [
                {"name": name, "pass": True, "details": {"run_id": payload["run_id"]}}
                for name in ("hello_ack", "goodbye_ack", "goodbye_done")
            ]
            if image == self.corrected and self.host_failure == "teardown":
                payload["host_checks"][-1]["pass"] = False
            if image == self.corrected and self.host_failure == "stale_run":
                payload["host_checks"][-1]["details"]["run_id"] += 1
            if image == self.broken:
                payload.update(aborted=True, results=[], summary={},
                               reset_report={"watchdog_late_task": 2, "active_command": 3})
                capture = {"observed_at_utc": "2026-12-03T12:00:00Z", "observed_monotonic_s": time.monotonic()}
                sidecar = dict(capture, run_id=payload["run_id"], profile="SAFE", reset_report=payload["reset_report"])
                report.with_suffix(".json.reset.json").write_text(json.dumps(sidecar), encoding="utf-8")
                if self.interrupt_after_checkpoint:
                    raise subprocess.TimeoutExpired(args, 300)
                payload["reset_capture"] = dict(capture, checkpoint_ms=0.5)
            report.write_text(json.dumps(payload), encoding="utf-8")
            (report.parent / "phase-clock.tsv").write_text(
                "dfu_start\t1.00\ndfu_end\t2.23\nport_start\t2.25\nport_end\t2.25\n"
                "collector_start\t2.26\ncollector_end\t3.50\n", encoding="ascii")
            return subprocess.CompletedProcess(args, 5 if image == self.broken else 0, "fake DFU/UART", "")
        if "--report" in args:
            try:
                result = firmware.firmware_safe_hil.load_and_validate_safe_report(Path(args[-1]))
            except firmware.firmware_safe_hil.SafeHilValidationError as exc:
                return subprocess.CompletedProcess(args, 2, str(exc), "")
        elif "--source-root" in args:
            result = firmware.firmware_safe_hil.validate_safe_source_contract(firmware.REPO_ROOT)
        else:
            assert args == ["which", "dfu-util"]
            result = {}
        return subprocess.CompletedProcess(args, 0, json.dumps(result), "")

    def dispatch(self, *, request, **kwargs):
        request = dict(request, production_repo=str(self.prod), development_repo=str(self.dev),
                       workflow_config=str(self.config), shared_python=sys.executable, port=str(self.port),
                       remote_session_root=str(self.root / "pi-reports"), firmware_state_path=str(self.state))
        self.last_request = request.copy()
        encoded = base64.urlsafe_b64encode(json.dumps(request).encode()).decode()
        out = io.StringIO()
        with self.monkeypatch.context() as patch, redirect_stdout(out):
            patch.setattr(sys, "argv", ["worker", encoded])
            patch.setattr(sys, "path", sys.path.copy())
            self.worker["main"]()
        return json.loads(out.getvalue())

    def attempt(self, *extra_args):
        (self.dev / self.artifact).write_bytes(self.candidate)
        output = self.root / "windows-reports"
        before = set(output.glob("*/roundtrip.json"))
        code = firmware.main(["--pi-host", "offline.invalid", "--output-root", str(output),
                              "--released-tag", self.tag, *extra_args])
        [path] = set(output.glob("*/roundtrip.json")) - before
        return code, path, json.loads(path.read_bytes())


@pytest.fixture
def printer(tmp_path, monkeypatch):
    return OfflinePrinter(tmp_path, monkeypatch)


def test_crash_capture_then_corrected_firmware_retest(printer):
    code, failed_path, failed = printer.attempt()
    assert code == 2 and failed["status"] == "failed"
    before = failed_path.read_bytes()
    failed_stage, restore = failed["remote_roundtrip"]["stages"]
    crash = failed_stage["collector_evidence"]
    assert crash["reset_report"]["watchdog_late_task"] == 2
    assert crash["sha256"] == firmware.file_sha256(Path(crash["path"]))
    assert failed_stage["safe_validation"] is None and restore["status"] == "passed"
    assert failed_stage["shell_phase_ms"] == {"dfu": 1230, "port": 0, "collector": 1240}
    printer.candidate = printer.corrected
    code, _, corrected = printer.attempt("--retest-of", str(failed_path))
    assert code == 0 and corrected["status"] == "passed"
    assert corrected["retest_of"]["collector_sha256"] == crash["sha256"]
    assert corrected["retest_of"]["report_sha256"] == hashlib.sha256(before).hexdigest()
    assert corrected["remote_roundtrip"]["retest_of_transaction_id"] == failed["transaction_id"]
    assert corrected["remote_roundtrip"]["windows_transaction_id"] == corrected["transaction_id"]
    assert corrected["fault_to_corrected_safe_ms"] >= 0
    assert failed_path.read_bytes() == before
    assert printer.dispatched == [printer.broken, printer.release, printer.corrected, printer.release]
    new_stage = corrected["remote_roundtrip"]["stages"][0]
    assert new_stage["safe_validation"]["result_count"] == 30
    assert new_stage["collector_evidence"]["startup_reset_report"] and new_stage["status"] == "passed"
    assert new_stage["duration_ms"] >= new_stage["validation_ms"] >= 0
    spans = corrected["timing"]["phases"]
    assert [s["phase"] for s in spans] == [
        "local_inventory", "pi_preflight", "artifact_provenance", "crash_retest_evidence",
        "safe_source", "pi_firmware_transaction", "pi_postflight",
    ]
    for span in spans:
        assert 0 <= span["offset_ms"] <= span["offset_ms"] + span["duration_ms"] <= corrected["timing"]["elapsed_ms"]


@pytest.mark.parametrize("refusal", ["same_image", "wrong_machine", "wrong_state", "startup_only", "conflict"])
def test_crash_retest_refusal_precedes_dispatch(printer, refusal):
    _, failed_path, failed = printer.attempt()
    if refusal != "same_image":
        printer.candidate = printer.corrected
    if refusal == "wrong_machine":
        printer.uuid = "different-printer"
    elif refusal == "wrong_state":
        failed["postflight_pi"]["firmware_state"]["sha256"] = "0" * 64
    elif refusal == "startup_only":
        failed["remote_roundtrip"]["stages"][0]["collector_evidence"]["reset_report"] = None
    elif refusal == "conflict":
        printer.conflicts = [{"command": "occupied"}]
    failed_path.write_text(json.dumps(failed), encoding="utf-8")
    code, _, result = printer.attempt("--retest-of", str(failed_path))
    assert code == 1 and result["status"] == "failed"
    assert result["timing"]["phases"] and "remote_roundtrip" not in result
    assert printer.dispatched == [printer.broken, printer.release]


def test_postflight_disconnect_retains_failed_stage_without_reissuing(printer):
    printer.lose_postflight = True
    code, _, report = printer.attempt()
    assert code == 1 and report["status"] == "failed"
    assert report["remote_roundtrip"]["stages"][0]["collector_evidence"]["reset_report"]
    assert report["timing"]["phases"][-1]["phase"] == "pi_postflight"
    assert printer.dispatched == [printer.broken, printer.release]


def test_checkpoint_survives_collector_interruption(printer):
    printer.interrupt_after_checkpoint = True
    code, _, result = printer.attempt()
    assert code == 2
    crash, restore = result["remote_roundtrip"]["stages"]
    assert crash["status"] == "failed" and crash["collector_evidence"]["status"] == "unavailable"
    checkpoint = crash["reset_checkpoint"]
    assert checkpoint["sha256"] == firmware.file_sha256(Path(checkpoint["path"]))
    assert checkpoint["reset_report"]["watchdog_late_task"] == 2
    assert restore["status"] == "passed"


@pytest.mark.parametrize("failure", ["teardown", "stale_run"])
def test_host_failure_overrides_candidate_mcu_pass(printer, failure):
    printer.candidate = printer.corrected
    printer.host_failure = failure
    code, _, result = printer.attempt()
    candidate, restore = result["remote_roundtrip"]["stages"]
    assert candidate["safe_validation"]["result_count"] == 30
    assert code == 2 and candidate["status"] == "failed" and restore["status"] == "passed"
    assert printer.dispatched == [printer.corrected, printer.release]


def test_one_offline_grant_covers_crash_correction_and_one_final_restore(printer):
    builds = [dict(commit=char * 40, sha256=hashlib.sha256(image).hexdigest())
              for char, image in [("a", printer.broken), ("b", printer.corrected)]]
    grant = SafePilotGrant(printer.uuid, "fake-lock", frozenset(b["sha256"] for b in builds),
                          expires_at=2700, recovery_reserve_s=600, max_attempts=2)
    request = {"development_repo": str(printer.dev), "shared_python": sys.executable, "port": str(printer.port)}
    attempts = []
    for index, (build, image) in enumerate(zip(builds, [printer.broken, printer.corrected])):
        grant.check_candidate(machine_uuid=printer.uuid, held_lock="fake-lock", artifact_sha256=build["sha256"],
                              outputs_verified_safe=True, revoked=False, attempts_started=len(attempts),
                              now=100 * index, attempt_timeout_s=300)
        if attempts:
            evidence = firmware.corrected_safe_candidate(attempts[0], builds[0], build)
            raw = Path(attempts[0]["collector_evidence"]["path"])
            assert firmware.file_sha256(raw) == evidence["collector_sha256"]
            assert attempts[0]["reset_checkpoint"]["reset_report"] == json.loads(raw.read_bytes())["reset_report"]
        session = printer.root / f"attempt-{index}"
        artifact = printer.dev / printer.artifact
        artifact.write_bytes(image)
        attempts.append(printer.worker["run_stage"](request, role="development", artifact=artifact, session=session))
    crash, corrected = attempts
    assert [crash["status"], corrected["status"]] == ["failed", "passed"]
    assert corrected["safe_validation"]["result_count"] == 30 and corrected["collector_evidence"]["run_id"] != evidence["run_id"]
    parent = {"pi_boot_id": crash["pi_boot_id"],
              "fault_observed_monotonic_s": crash["collector_evidence"]["reset_capture"]["observed_monotonic_s"]}
    assert firmware.fault_to_corrected_verdict_ms(parent, corrected) >= 0
    assert firmware.fault_to_corrected_verdict_ms(dict(parent, pi_boot_id="old-boot"), corrected) is None
    assert firmware.fault_to_corrected_verdict_ms(parent, crash) is None
    restore = printer.worker["run_stage"](request, role="released-restore", artifact=printer.prod / printer.artifact,
                                           session=session)
    assert printer.dispatched == [printer.broken, printer.corrected, printer.release]
    assert restore["status"] == "passed" and restore["safe_validation"]["result_count"] == 30
    assert firmware.file_sha256(raw) == evidence["collector_sha256"]


@pytest.mark.parametrize("change", [
    {"machine_uuid": "other"}, {"held_lock": ""}, {"outputs_verified_safe": False},
    {"revoked": True}, {"artifact_sha256": "outside"}, {"attempts_started": 2},
    {"now": 1900}, {"now": 2700},
])
def test_pilot_refuses_candidate_outside_grant(change):
    grant = SafePilotGrant("printer", "lock", frozenset(["corrected"]), 2700, 600, 2)
    observed = dict(machine_uuid="printer", held_lock="lock", artifact_sha256="corrected",
                    outputs_verified_safe=True, revoked=False, attempts_started=1, now=120, attempt_timeout_s=300)
    with pytest.raises(ValueError):
        grant.check_candidate(**(observed | change))


def test_phase_clock_keeps_partial_evidence_and_rejects_malformed_markers(printer):
    path = printer.root / "timing.tsv"
    parse = printer.worker["shell_phase_ms"]
    path.write_text("dfu_start\t1.00\ndfu_end\t1.25\nport_start\t1.25\n", encoding="ascii")
    assert parse(path) == {"dfu": 250}
    for corrupt in ["dfu_start\tnan", "port_start\t0.1", "dfu_start\t2\ndfu_end\t1"]:
        path.write_text(corrupt, encoding="ascii")
        with pytest.raises(ValueError):
            parse(path)


@pytest.mark.parametrize(("failure", "exit_code", "phases"), [
    ("", 0, ["dfu", "port", "collector"]),
    ("dfu", 3, ["dfu"]),
    ("collector", 5, ["dfu", "port", "collector"]),
])
def test_shell_records_completed_phases_on_success_and_failure(printer, failure, exit_code, phases):
    if os.name == "nt":
        bash = Path(shutil.which("git")).resolve().parents[1] / "bin/bash.exe"
    else:
        bash = shutil.which("bash")
    root = printer.root / "shell"
    for name in ("hil", "tools", "bin"):
        (root / name).mkdir(parents=True)
    shutil.copyfile(firmware.REPO_ROOT / "firmware/hil/flash_and_test.sh", root / "hil/flash_and_test.sh")
    for name in ("tools/run_selftest.py", "dfu_update.py"):
        (root / name).write_text("raise RuntimeError('test requires fake python3')\n", encoding="ascii")
    for name in ("firmware.bin", "uart"):
        (root / name).touch()
    standins = {
        "dfu-util": "exit 98",
        "python3": """
case "$2" in
  *dfu_update.py) [[ "$SIMULATED_FAILURE" != dfu ]] ;;
  *run_selftest.py) [[ " $* " == *" --checkpoint-reset "* && "$SIMULATED_FAILURE" != collector ]] ;;
  *) exit 97 ;;
esac
""",
    }
    for name, body in standins.items():
        path = root / "bin" / name
        path.write_text("#!/usr/bin/env bash\n" + body + "\n", encoding="ascii", newline="\n")
        path.chmod(0o755)
    command = ('export PATH="$PWD/bin:$PATH"; exec bash hil/flash_and_test.sh --record-timing '
               '--bin firmware.bin --dfu-script "$PWD/dfu_update.py" --port "$PWD/uart" --log-dir logs')
    result = subprocess.run([bash, "-c", command], cwd=root, capture_output=True, text=True,
                            env=dict(os.environ, SIMULATED_FAILURE=failure), timeout=30)
    assert result.returncode == exit_code, result.stdout + result.stderr
    assert list(printer.worker["shell_phase_ms"](root / "logs/phase-clock.tsv")) == phases
