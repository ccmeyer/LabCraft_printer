"""Exact-commit, SAFE-only Pi development firmware round-trip workflow.

The only Slice 5 mutation is a bounded development flash followed immediately
by a prevalidated released-firmware restore. Both stages must pass the strict
plain-SAFE contract. All logs and receipts live outside both Git worktrees.
"""

from __future__ import annotations

import argparse
import base64
from contextlib import contextmanager
from datetime import datetime, timezone
import getpass
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import subprocess
import sys
import time
from typing import Any, Mapping, Sequence
from uuid import uuid4

import firmware_safe_hil
import pi_development_workflow as workflow


REPO_ROOT = Path(__file__).resolve().parents[1]
SCHEMA_NAME = "labcraft.pi_development_firmware_roundtrip"
SCHEMA_VERSION = 1
ARTIFACT_RELATIVE_PATH = "firmware/artifacts/LabCraft_firmware.bin"
DEFAULT_RELEASED_TAG = "v1.3.0-rc.8"
DEFAULT_REMOTE_ROOT = (
    "/home/labcraft/.local/share/LabCraft/LabCraft Printer/"
    "development-workflow/firmware-sessions"
)
DEFAULT_OUTPUT_ROOT = (
    Path(os.environ.get("LOCALAPPDATA") or Path.home() / ".local/share")
    / "LabCraft/development-workflow/firmware"
)


class FirmwareWorkflowError(RuntimeError):
    """Raised when the exact, recoverable SAFE lane cannot be proven."""


class SupervisorTiming:
    def __init__(self) -> None:
        self.start = time.monotonic_ns()
        self.started_at_utc = datetime.now(timezone.utc).isoformat()
        self.phases: list[dict[str, Any]] = []

    @contextmanager
    def phase(self, name: str):
        begin = time.monotonic_ns()
        span = {"phase": name, "offset_ms": (begin - self.start) / 1e6}
        self.phases.append(span)
        try:
            yield
        except Exception:
            span["outcome"] = "error"
            raise
        else:
            span["outcome"] = "returned"
        finally:
            span["duration_ms"] = (time.monotonic_ns() - begin) / 1e6

    def snapshot(self) -> dict[str, Any]:
        return {
            "clock": "windows_monotonic",
            "started_at_utc": self.started_at_utc,
            "elapsed_ms": (time.monotonic_ns() - self.start) / 1e6,
            "phases": self.phases,
        }


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _git_bytes(repo: Path, revision_path: str) -> bytes:
    completed = subprocess.run(
        ["git", "show", revision_path], cwd=repo, capture_output=True, check=False
    )
    if completed.returncode != 0:
        detail = completed.stderr.decode("utf-8", errors="replace").strip()
        raise FirmwareWorkflowError(f"Git cannot read {revision_path}: {detail}")
    return completed.stdout


def _git_text(repo: Path, *arguments: str) -> str:
    completed = subprocess.run(
        ["git", *arguments], cwd=repo, capture_output=True, text=True, check=False
    )
    if completed.returncode != 0:
        raise FirmwareWorkflowError(
            f"Git command failed: {' '.join(arguments)}: "
            f"{(completed.stderr or completed.stdout).strip()}"
        )
    return completed.stdout.strip()


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def collect_local_artifact_provenance(
    repo_root: Path, *, head: str, released_tag: str
) -> dict[str, Any]:
    root = repo_root.resolve()
    artifact = root / ARTIFACT_RELATIVE_PATH
    if not artifact.is_file():
        raise FirmwareWorkflowError(f"Development artifact is missing: {artifact}")
    tracked = _git_bytes(root, f"{head}:{ARTIFACT_RELATIVE_PATH}")
    working = artifact.read_bytes()
    if working != tracked:
        raise FirmwareWorkflowError(
            "Working development firmware bytes differ from the exact HEAD artifact."
        )

    tag_commit = _git_text(root, "rev-parse", f"refs/tags/{released_tag}^{{commit}}")
    version = _git_bytes(root, f"{released_tag}:VERSION").decode("utf-8").strip()
    if version != released_tag:
        raise FirmwareWorkflowError(
            f"Released tag VERSION is {version!r}, expected {released_tag!r}."
        )
    manifest_path = f"releases/{released_tag}.json"
    try:
        manifest = json.loads(_git_bytes(root, f"{released_tag}:{manifest_path}"))
    except json.JSONDecodeError as exc:
        raise FirmwareWorkflowError("Released firmware manifest is invalid JSON.") from exc
    required = manifest.get("requires_firmware")
    if (
        manifest.get("schema_version") != "labcraft_release_v1"
        or manifest.get("version") != released_tag
        or manifest.get("tag") != released_tag
        or not isinstance(required, Mapping)
        or required.get("artifact") != ARTIFACT_RELATIVE_PATH
    ):
        raise FirmwareWorkflowError(
            "Released tag manifest does not bind the expected firmware artifact."
        )
    released_bytes = _git_bytes(root, f"{released_tag}:{ARTIFACT_RELATIVE_PATH}")
    return {
        "development": {
            "commit": head,
            "path": str(artifact),
            "relative_path": ARTIFACT_RELATIVE_PATH,
            "sha256": _sha256_bytes(working),
            "size": len(working),
            "tracked_at_head": True,
        },
        "released": {
            "tag": released_tag,
            "tag_commit": tag_commit,
            "version": version,
            "manifest_path": manifest_path,
            "manifest_sha256": _sha256_bytes(
                json.dumps(
                    manifest, sort_keys=True, separators=(",", ":"), ensure_ascii=False
                ).encode("utf-8")
            ),
            "artifact_relative_path": ARTIFACT_RELATIVE_PATH,
            "sha256": _sha256_bytes(released_bytes),
            "size": len(released_bytes),
        },
    }


def validate_remote_session_root(
    path: str, *, pi_user: str, production_repo: str, development_repo: str
) -> None:
    session = PurePosixPath(path)
    production = PurePosixPath(production_repo)
    development = PurePosixPath(development_repo)
    if not session.is_absolute() or ".." in session.parts:
        raise FirmwareWorkflowError("Remote firmware session root must be absolute.")
    if (
        session in {PurePosixPath("/"), PurePosixPath(f"/home/{pi_user}")}
        or session in {production, development}
        or production in session.parents
        or development in session.parents
        or session in production.parents
        or session in development.parents
    ):
        raise FirmwareWorkflowError(
            "Remote firmware session root must be external to both worktrees."
        )


REMOTE_FIRMWARE_ROUNDTRIP = r'''
from __future__ import annotations

import base64
from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import subprocess
import sys
import time
from uuid import uuid4


def now():
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def sha_bytes(data):
    return hashlib.sha256(data).hexdigest()


def sha_file(path):
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def run(args, *, cwd=None, timeout=30, env=None, text=True):
    return subprocess.run(
        list(args), cwd=cwd, capture_output=True, text=text, check=False,
        timeout=timeout, env=env,
    )


def git_text(repo, *args):
    result = run(["git", *args], cwd=repo)
    if result.returncode:
        raise RuntimeError(f"Git failed in {repo}: {(result.stderr or result.stdout).strip()}")
    return result.stdout.strip()


def git_bytes(repo, revision_path):
    result = run(["git", "show", revision_path], cwd=repo, text=False)
    if result.returncode:
        raise RuntimeError(
            f"Git cannot read {revision_path}: {result.stderr.decode(errors='replace').strip()}"
        )
    return result.stdout


def atomic_json(path, payload):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.parent / f".{path.name}.{uuid4()}.tmp"
    data = json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=False) + "\n"
    try:
        with temporary.open("x", encoding="utf-8", newline="\n") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        try:
            temporary.unlink()
        except FileNotFoundError:
            pass


def worktree_state(path):
    return {
        "head": git_text(path, "rev-parse", "HEAD"),
        "branch": git_text(path, "branch", "--show-current") or None,
        "status": git_text(path, "status", "--porcelain=v1", "--untracked-files=all").splitlines(),
    }


def relevant_processes():
    own = os.getpid()
    patterns = (
        "FreeRTOS-interface/App.py", "update_and_restart.py", "dfu_update.py",
        "flash_and_test.sh", "run_selftest.py", "run_fw_hil_windows",
    )
    found = []
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit() or int(entry.name) == own:
            continue
        try:
            command = (entry / "cmdline").read_bytes().replace(b"\0", b" ").decode(errors="replace")
        except OSError:
            continue
        if command and any(pattern in command for pattern in patterns):
            found.append({"pid": int(entry.name), "command": command.strip()})
    return sorted(found, key=lambda item: item["pid"])


def stage_command(request, *, artifact, stage_dir):
    development = Path(request["development_repo"])
    return [
        "bash", str(development / "firmware/hil/flash_and_test.sh"),
        "--bin", str(artifact),
        "--dfu-script", str(development / "FreeRTOS-interface/dfu_update.py"),
        "--port", request["port"],
        "--profile", "SAFE",
        "--mode", "full",
        "--report", str(stage_dir / "safe-report.json"),
        "--log-dir", str(stage_dir),
        "--record-timing",
        "--selftest-timeout-ms", "120000",
        "--progress-timeout-ms", "30000",
        "--activity-timeout-ms", "120000",
        "--status-only-timeout-ms", "10000",
    ]


def collector_evidence(path):
    evidence = {"path": str(path)}
    try:
        raw = path.read_bytes()
        evidence["sha256"] = sha_bytes(raw)
        payload = json.loads(raw)
        if not isinstance(payload, dict):
            raise ValueError("Collector report is not an object.")
        evidence.update({key: payload.get(key) for key in (
            "run_id", "profile", "aborted", "started_at", "finished_at",
            "startup_reset_report", "reset_report", "reset_capture", "observed_at_utc", "observed_monotonic_s",
        )})
        checks = payload.get("host_checks", [])
        evidence["failed_host_checks"] = [
            check.get("name") if isinstance(check, dict) else "malformed check"
            for check in checks if not isinstance(check, dict) or check.get("pass") is not True
        ]
        # The bare 30-row MCU inventory can pass even when host teardown failed.
        required = {"hello_ack", "goodbye_ack", "goodbye_done"}
        correlated = [
            check.get("name") for check in checks
            if isinstance(check, dict) and check.get("name") in required
            and isinstance(check.get("details"), dict)
            and check["details"].get("run_id") == evidence["run_id"]
        ]
        evidence["host_handshake_complete"] = (
            type(evidence["run_id"]) is int and sorted(correlated) == sorted(required)
        )
        evidence["status"] = "captured"
    except (OSError, ValueError, TypeError) as exc:
        evidence.update(status="unavailable", error=str(exc))
    return evidence


def shell_phase_ms(path):
    # Incomplete stages retain their start marker on disk. Report a duration
    # only for a complete pair on the same boot clock.
    if not path.exists():
        return {}
    marks = {}
    expected = ("dfu_start", "dfu_end", "port_start", "port_end", "collector_start", "collector_end")
    previous = 0.0
    for index, line in enumerate(path.read_text(encoding="ascii").splitlines()):
        name, seconds = line.split("\t")
        stamp = float(seconds)
        if (index >= len(expected) or expected[index] != name
                or not math.isfinite(stamp) or stamp < previous):
            raise ValueError("Invalid phase marker order or boot-clock value")
        marks[name] = previous = stamp
    return {
        phase: round(1000 * (marks[phase + "_end"] - marks[phase + "_start"]))
        for phase in ("dfu", "port", "collector")
        if phase + "_start" in marks and phase + "_end" in marks
    }


def pi_boot_id():
    try:
        return Path("/proc/sys/kernel/random/boot_id").read_text().strip()
    except OSError:
        return None


def run_stage(request, *, role, artifact, session):
    stage_dir = session / role
    stage_dir.mkdir(parents=True, exist_ok=False)
    command = stage_command(request, artifact=artifact, stage_dir=stage_dir)
    if "FULL" in command or any("selector" in item or "camera" in item for item in command):
        raise RuntimeError("Internal refusal: generated command is not plain SAFE.")
    env = dict(os.environ)
    env["PATH"] = str(Path(request["shared_python"]).parent) + os.pathsep + env.get("PATH", "")
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    started = now()
    begin = time.monotonic_ns()
    raw_path = stage_dir / "safe-report.json"
    log_path = stage_dir / "supervisor-output.log"
    stage = {
        "role": role,
        "status": "failed",
        "started_at_utc": started,
        "artifact_path": str(artifact),
        "artifact_sha256": sha_file(artifact),
        "command": command,
        "exit_code": None,
        "log_path": str(log_path),
        "safe_validation": None,
        "safe_validation_error": None,
    }
    try:
        result = run(command, cwd=Path(request["development_repo"]), timeout=300, env=env)
        stage["exit_code"] = result.returncode
        log_path.write_text(result.stdout + result.stderr, encoding="utf-8", newline="\n")
        stage["log_sha256"] = sha_file(log_path)
        validate_begin = time.monotonic_ns()
        try:
            validation_result = run(
                [request["shared_python"],
                 str(Path(request["development_repo"]) / "tools/firmware_safe_hil.py"),
                 "--report", str(raw_path)],
                cwd=Path(request["development_repo"]), timeout=30, env=env,
            )
            if validation_result.returncode == 0:
                stage["safe_validation"] = json.loads(validation_result.stdout)
            else:
                stage["safe_validation_error"] = (validation_result.stdout + validation_result.stderr).strip()
        finally:
            stage["validation_ms"] = (time.monotonic_ns() - validate_begin) / 1e6
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        stage["error"] = str(exc)
    captured = collector_evidence(raw_path)
    stage["collector_evidence"] = captured
    checkpoint = stage_dir / "safe-report.json.reset.json"
    if checkpoint.is_file():
        # Available even if the collector lost serial before its final report.
        stage["reset_checkpoint"] = collector_evidence(checkpoint)
    validation = stage["safe_validation"]
    if (stage["exit_code"] == 0 and captured["status"] == "captured"
            and isinstance(validation, dict) and validation.get("status") == "passed"
            and validation.get("report_sha256") == captured["sha256"]
            and "reset_checkpoint" not in stage
            and captured["reset_report"] is None and captured["host_handshake_complete"]
            and not captured["failed_host_checks"]):
        stage["status"] = "passed"
    try:
        stage["shell_phase_ms"] = shell_phase_ms(stage_dir / "phase-clock.tsv")
    except (OSError, ValueError, OverflowError) as exc:
        stage["timing_error"] = str(exc)
    stage["duration_ms"] = (time.monotonic_ns() - begin) / 1e6
    stage["completed_monotonic_s"] = time.monotonic()
    stage["pi_boot_id"] = pi_boot_id()
    stage["completed_at_utc"] = now()
    # This attempt's evidence must outlive the next reset and the SSH client.
    atomic_json(stage_dir / "stage.json", stage)
    return stage


def main():
    request = json.loads(base64.urlsafe_b64decode(sys.argv[1]).decode("utf-8"))
    production = Path(request["production_repo"]).resolve()
    development = Path(request["development_repo"]).resolve()
    shared_python = Path(request["shared_python"]).resolve()
    workflow_config = Path(request["workflow_config"]).resolve()
    remote_root = Path(request["remote_session_root"]).resolve()
    session_id = str(uuid4())
    session = remote_root / session_id
    session.mkdir(parents=True, exist_ok=False)
    report_path = session / "roundtrip.json"
    report = {
        "schema_name": "labcraft.pi_development_firmware_remote_roundtrip",
        "schema_version": 1,
        "transaction_id": session_id,
        "windows_transaction_id": request.get("windows_transaction_id"),
        "retest_of_transaction_id": request.get("retest_of_transaction_id"),
        "operator": request["operator"],
        "started_at_utc": now(),
        "session_path": str(session),
        "status": "preflight",
        "stages": [],
        "action": request["action"],
    }
    try:
        if not production.is_dir() or not development.is_dir():
            raise RuntimeError("Both protected and development worktrees must exist.")
        production_state = worktree_state(production)
        development_state = worktree_state(development)
        if production_state["head"] != request["expected_production_head"]:
            raise RuntimeError("Protected production HEAD changed before firmware qualification.")
        if production_state["branch"] != request["expected_production_branch"] or production_state["status"]:
            raise RuntimeError("Protected production worktree is not clean on the expected branch.")
        if development_state != {
            "head": request["expected_commit"], "branch": None, "status": []
        }:
            raise RuntimeError("Development worktree is not clean/detached at the exact commit.")
        if relevant_processes():
            raise RuntimeError("A conflicting app, updater, DFU, or HIL process is running.")
        if not shared_python.is_file() or not os.access(shared_python, os.X_OK):
            raise RuntimeError("Shared production interpreter is unavailable.")
        if not workflow_config.is_file():
            raise RuntimeError("Persisted development workflow configuration changed.")
        workflow_payload = json.loads(workflow_config.read_text(encoding="utf-8"))
        workflow_canonical_sha256 = sha_bytes(
            json.dumps(workflow_payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        )
        if workflow_canonical_sha256 != request["workflow_config_canonical_sha256"]:
            raise RuntimeError("Persisted development workflow configuration changed.")
        if not Path(request["port"]).exists():
            raise RuntimeError("Configured SAFE serial port is unavailable.")
        if run(["which", "dfu-util"]).returncode != 0:
            raise RuntimeError("dfu-util recovery command is unavailable.")

        source_validation = run(
            [request["shared_python"], str(development / "tools/firmware_safe_hil.py"),
             "--source-root", str(development)],
            cwd=development,
        )
        if source_validation.returncode:
            raise RuntimeError(f"SAFE source contract failed: {source_validation.stdout.strip()}")
        report["safe_source_contract"] = json.loads(source_validation.stdout)

        dev_artifact = development / request["artifact_relative_path"]
        dev_tracked = git_bytes(development, f'{request["expected_commit"]}:{request["artifact_relative_path"]}')
        if not dev_artifact.is_file() or dev_artifact.read_bytes() != dev_tracked:
            raise RuntimeError("Pi development artifact differs from its exact commit.")
        if sha_file(dev_artifact) != request["development_artifact_sha256"]:
            raise RuntimeError("Windows/Pi development artifact SHA-256 differs.")

        tag = request["released_tag"]
        tag_commit = git_text(production, "rev-parse", f"refs/tags/{tag}^{{commit}}")
        if tag_commit != request["released_tag_commit"]:
            raise RuntimeError("Pi released tag commit differs from Windows provenance.")
        version = git_bytes(production, f"{tag}:VERSION").decode().strip()
        manifest = json.loads(git_bytes(production, f"{tag}:releases/{tag}.json"))
        required = manifest.get("requires_firmware")
        if (
            version != tag or manifest.get("version") != tag or manifest.get("tag") != tag
            or not isinstance(required, dict)
            or required.get("artifact") != request["artifact_relative_path"]
        ):
            raise RuntimeError("Pi released tag manifest does not bind the recovery artifact.")
        release_tag_bytes = git_bytes(production, f'{tag}:{request["artifact_relative_path"]}')
        release_artifact = production / request["artifact_relative_path"]
        if not release_artifact.is_file() or release_artifact.read_bytes() != release_tag_bytes:
            raise RuntimeError("Protected-checkout recovery artifact differs from the released tag.")
        if sha_file(release_artifact) != request["released_artifact_sha256"]:
            raise RuntimeError("Windows/Pi released recovery artifact SHA-256 differs.")

        report["preflight"] = {
            "production_worktree": production_state,
            "development_worktree": development_state,
            "workflow_config_file_sha256": sha_file(workflow_config),
            "workflow_config_canonical_sha256": workflow_canonical_sha256,
            "recovery_command": "dfu-util",
            "development_artifact_sha256": sha_file(dev_artifact),
            "released_tag": tag,
            "released_tag_commit": tag_commit,
            "released_artifact_sha256": sha_file(release_artifact),
            "processes": [],
        }
        request_path = session / "request.json"
        atomic_json(request_path, request)
        sys.path.insert(0, str(development / "tools"))
        import firmware_state

        state_path = Path(request["firmware_state_path"]).resolve()
        previous_released = {
            "tag": tag,
            "source_commit": tag_commit,
            "artifact_path": str(release_artifact),
            "artifact_sha256": sha_file(release_artifact),
        }
        try:
            state_before = firmware_state.load_state(state_path)
            report["firmware_state_before"] = {
                "role": state_before.role, "sha256": state_before.sha256,
                "revision": state_before.payload["state_revision"],
            }
        except Exception as exc:
            state_before = None
            report["firmware_state_before"] = {"status": "absent_or_invalid", "error": str(exc)}

        current_state = state_before

        def transition(role, artifact, source_commit, flash_evidence, safe_evidence):
            nonlocal current_state
            current_state = firmware_state.transition_state(
                state_path, role=role, machine_id=workflow_payload["machine_id"],
                source_commit=source_commit, artifact_path=artifact,
                artifact_sha256=sha_file(artifact), flash_transaction_id=session_id,
                operator=request["operator"], flash_evidence_path=flash_evidence,
                safe_evidence_path=safe_evidence,
                previous_known_good_released=previous_released,
                expected_previous_sha256=(current_state.sha256 if current_state is not None else None),
            )
            report.setdefault("firmware_state_transitions", []).append({
                "role": current_state.role, "sha256": current_state.sha256,
                "revision": current_state.payload["state_revision"],
            })

        development_stage = None
        released_stage = None
        action = request["action"]
        if action in {"roundtrip", "activate-development"}:
            transition("recovery-required", dev_artifact, request["expected_commit"], request_path, request_path)
            try:
                development_stage = run_stage(
                    request, role="development", artifact=dev_artifact, session=session
                )
                if development_stage.get("status") == "passed":
                    safe_report = session / "development" / "safe-report.json"
                    transition("development", dev_artifact, request["expected_commit"],
                               Path(development_stage["log_path"]), safe_report)
            except Exception as exc:
                development_stage = {"role": "development", "status": "failed", "error": str(exc)}
            report["stages"].append(development_stage)

        if action in {"roundtrip", "restore-released"}:
            try:
                try:
                    current_state = firmware_state.load_state(state_path)
                except Exception:
                    current_state = None
                transition("recovery-required", release_artifact, tag_commit, request_path, request_path)
                released_stage = run_stage(
                    request, role="released-restore", artifact=release_artifact, session=session
                )
                if released_stage.get("status") == "passed":
                    safe_report = session / "released-restore" / "safe-report.json"
                    transition("released", release_artifact, tag_commit,
                               Path(released_stage["log_path"]), safe_report)
            except Exception as exc:
                released_stage = {"role": "released-restore", "status": "failed", "error": str(exc)}
            report["stages"].append(released_stage)

        post_production = worktree_state(production)
        post_development = worktree_state(development)
        post_processes = relevant_processes()
        report["postflight"] = {
            "production_worktree": post_production,
            "development_worktree": post_development,
            "processes": post_processes,
        }
        restored = released_stage is not None and released_stage.get("status") == "passed"
        qualified = development_stage is not None and development_stage.get("status") == "passed"
        unchanged = post_production == production_state and post_development == development_state
        final_state = firmware_state.load_state(state_path)
        report["firmware_state_after"] = {
            "role": final_state.role, "sha256": final_state.sha256,
            "revision": final_state.payload["state_revision"],
        }
        report["final_firmware_role"] = final_state.role
        stage_success = (
            restored and qualified if action == "roundtrip"
            else restored if action == "restore-released"
            else qualified and final_state.role == "development"
        )
        report["status"] = "passed" if stage_success and unchanged and not post_processes else "failed"
        if action in {"roundtrip", "restore-released"} and not restored:
            report["failure"] = "Released firmware could not be restored and SAFE-verified."
        elif action in {"roundtrip", "activate-development"} and not qualified:
            report["failure"] = "Development firmware did not pass SAFE; released firmware was restored."
        elif not unchanged or post_processes:
            report["failure"] = "Protected postflight differs after released restoration."
    except Exception as exc:
        report["status"] = "failed"
        try:
            failed_state = firmware_state.load_state(
                Path(request["firmware_state_path"]).resolve()
            )
            report["final_firmware_role"] = failed_state.role
            report["firmware_state_after"] = {
                "role": failed_state.role, "sha256": failed_state.sha256,
                "revision": failed_state.payload["state_revision"],
            }
        except Exception:
            report["final_firmware_role"] = "unchanged-preflight"
        report["failure"] = str(exc)
    report["completed_at_utc"] = now()
    atomic_json(report_path, report)
    report["report_path"] = str(report_path)
    report["report_sha256"] = sha_file(report_path)
    print(json.dumps(report, sort_keys=True, separators=(",", ":")))


if __name__ == "__main__":
    main()
'''


def run_remote_roundtrip(
    *,
    pi_host: str,
    pi_user: str,
    identity_file: Path | None,
    request: Mapping[str, Any],
    timeout_seconds: int = 720,
) -> dict[str, Any]:
    target = pi_host if "@" in pi_host else f"{pi_user}@{pi_host}"
    encoded = base64.urlsafe_b64encode(
        json.dumps(dict(request), sort_keys=True).encode("utf-8")
    ).decode("ascii")
    command = [
        "ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=15",
        "-o", "ServerAliveInterval=15", "-o", "ServerAliveCountMax=8",
    ]
    if identity_file is not None:
        command.extend(["-i", str(identity_file)])
    command.extend([target, "python3", "-", encoded])
    try:
        completed = subprocess.run(
            command, input=REMOTE_FIRMWARE_ROUNDTRIP, capture_output=True,
            text=True, check=False, timeout=timeout_seconds,
        )
    except subprocess.TimeoutExpired as exc:
        raise FirmwareWorkflowError(
            "Remote firmware round-trip timed out; released state must be inspected."
        ) from exc
    if completed.returncode != 0:
        raise FirmwareWorkflowError(
            "Remote firmware supervisor failed before returning evidence: "
            + (completed.stderr or completed.stdout).strip()
        )
    try:
        payload = json.loads(completed.stdout)
    except json.JSONDecodeError as exc:
        raise FirmwareWorkflowError("Pi returned malformed firmware evidence.") from exc
    if not isinstance(payload, dict):
        raise FirmwareWorkflowError("Pi firmware evidence is not an object.")
    return payload


def build_local_report() -> dict[str, Any]:
    return {
        "schema_name": SCHEMA_NAME,
        "schema_version": SCHEMA_VERSION,
        "transaction_id": str(uuid4()),
        "started_at_utc": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "status": "preflight",
        "local": {},
        "preflight_pi": {},
        "artifact_provenance": {},
    }


def write_report(report: Mapping[str, Any], output_root: Path) -> Path:
    timestamp = str(report["started_at_utc"]).replace("-", "").replace(":", "").replace(".", "")
    directory = output_root.resolve() / f"{timestamp}_{report['transaction_id']}"
    path = directory / "roundtrip.json"
    workflow._atomic_json(path, report)
    return path


def corrected_safe_candidate(crash, previous, candidate):
    """Extract a failed SAFE run's identity and bind it to distinct corrected bytes."""
    evidence = crash["collector_evidence"]
    if crash["status"] != "failed" or (evidence["status"], evidence["profile"]) != ("captured", "SAFE"):
        raise ValueError("missing a failed SAFE collector report")
    if evidence["aborted"] is not True or not isinstance(evidence["reset_report"], dict) or not evidence["reset_report"]:
        raise ValueError("missing an unexpected in-test MCU reset")
    if type(evidence["run_id"]) is not int or not 0 <= evidence["run_id"] <= 0xFFFFFFFF:
        raise ValueError("invalid collector run ID")
    for build in (previous, candidate):
        if not re.fullmatch("[0-9a-f]{40}", build["commit"]) or not re.fullmatch("[0-9a-f]{64}", build["sha256"]):
            raise ValueError("invalid candidate provenance")
    if not re.fullmatch("[0-9a-f]{64}", evidence["sha256"]) or crash["artifact_sha256"] != previous["sha256"]:
        raise ValueError("invalid failed report digest or artifact binding")
    if previous["commit"] == candidate["commit"] or previous["sha256"] == candidate["sha256"]:
        raise ValueError("a corrected source revision and artifact are required")
    return {"source_commit": previous["commit"], "artifact_sha256": previous["sha256"],
            "run_id": evidence["run_id"], "collector_sha256": evidence["sha256"]}


def fault_to_corrected_verdict_ms(parent: Mapping[str, Any], stage: Mapping[str, Any]) -> float | None:
    """Compare Pi CLOCK_MONOTONIC timestamps only within one boot and a passing candidate."""
    start = parent.get("fault_observed_monotonic_s")
    end = stage.get("completed_monotonic_s")
    if (stage.get("role") != "development" or stage.get("status") != "passed"
            or not parent.get("pi_boot_id") or parent["pi_boot_id"] != stage.get("pi_boot_id")
            or type(start) not in (int, float) or type(end) not in (int, float)
            or not 0 <= start <= end < float("inf")):
        return None
    return (end - start) * 1000


def crash_retest_reference(
    path: Path, current_pi: Mapping[str, Any], candidate: Mapping[str, Any]
) -> dict[str, Any]:
    """Link a corrected roundtrip to its failed predecessor without granting a flash."""
    raw = path.read_bytes()
    try:
        parent = json.loads(raw)
        remote = parent["remote_roundtrip"]
        if (parent["schema_name"], parent["schema_version"], parent["status"]) != (SCHEMA_NAME, 1, "failed"):
            raise ValueError("expected a failed firmware report")
        if (remote["action"], remote["status"], remote["final_firmware_role"]) != ("roundtrip", "failed", "released"):
            raise ValueError("the previous roundtrip has no verified released recovery")
        crash, restore = remote["stages"]
        if (crash["role"], crash["status"], restore["role"], restore["status"]) != (
            "development", "failed", "released-restore", "passed"
        ):
            raise ValueError("expected a failed candidate followed by a successful restore")
        post = parent["postflight_pi"]
        for key in ("machine_id", "machine_uuid"):
            value = post["development_machine_data"]["selected"][key]
            if not value or current_pi["development_machine_data"]["selected"][key] != value:
                raise ValueError("development printer identity changed")
        state = current_pi["firmware_state"]
        if (state["valid"] is not True or state["role"] != "released"
                or not re.fullmatch("[0-9a-f]{64}", state["sha256"])
                or state["sha256"] != post["firmware_state"]["sha256"]):
            raise ValueError("released firmware state differs from the previous postflight")
        previous = parent["artifact_provenance"]["development"]
        capture = crash["collector_evidence"].get("reset_capture") or {}
        return {
            "transaction_id": parent["transaction_id"], "report_path": str(path.resolve()),
            "report_sha256": _sha256_bytes(raw), **corrected_safe_candidate(crash, previous, candidate),
            "pi_boot_id": crash.get("pi_boot_id"),
            "fault_observed_monotonic_s": capture.get("observed_monotonic_s"),
        }
    except (ValueError, TypeError, KeyError) as exc:
        raise FirmwareWorkflowError(f"Invalid crash retest reference: {exc}") from exc


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--action",
        choices=("roundtrip", "restore-released", "activate-development"),
        default="roundtrip",
    )
    parser.add_argument("--pi-host", required=True)
    parser.add_argument("--pi-user", default="labcraft")
    parser.add_argument("--ssh-identity-file", type=Path)
    parser.add_argument("--production-repo", default=workflow.DEFAULT_PRODUCTION_REPO)
    parser.add_argument("--development-repo", default=workflow.DEFAULT_DEVELOPMENT_REPO)
    parser.add_argument("--shared-python", default=workflow.DEFAULT_SHARED_PYTHON)
    parser.add_argument("--workflow-config", default=workflow.DEFAULT_WORKFLOW_CONFIG)
    parser.add_argument("--released-tag", default=DEFAULT_RELEASED_TAG)
    parser.add_argument("--port", default="/dev/ttyAMA0")
    parser.add_argument("--operator", default=getpass.getuser())
    parser.add_argument(
        "--firmware-state-path",
        default=(
            "/home/labcraft/.local/share/LabCraft/LabCraft Printer/"
            "development-workflow/firmware-state.json"
        ),
    )
    parser.add_argument("--attended-confirmation")
    parser.add_argument("--execute", action="store_true")
    parser.add_argument("--remote-session-root", default=DEFAULT_REMOTE_ROOT)
    parser.add_argument("--output-root", type=Path, default=DEFAULT_OUTPUT_ROOT)
    parser.add_argument("--retest-of", type=Path, help="Previous failed SAFE roundtrip report")
    parser.add_argument("--dry-run", action="store_true")
    return parser


def _identity(path: Path | None) -> Path | None:
    if path is None:
        return None
    candidate = path.expanduser()
    if not candidate.is_absolute():
        candidate = REPO_ROOT / candidate
    candidate = candidate.resolve()
    if not candidate.is_file():
        raise FirmwareWorkflowError(f"SSH identity file does not exist: {candidate}")
    return candidate


def main(argv: Sequence[str] | None = None) -> int:
    timing = SupervisorTiming()
    args = build_parser().parse_args(argv)
    try:
        root = args.output_root.resolve()
        if (not args.output_root.is_absolute() or root in (Path(root.anchor), Path.home())
                or any((parent / ".git").exists() for parent in (root, *root.parents))):
            raise FirmwareWorkflowError("Windows evidence requires an absolute directory outside Git worktrees.")
        identity = _identity(args.ssh_identity_file)
        workflow.validate_remote_paths(
            pi_user=args.pi_user,
            production_repo=args.production_repo,
            development_repo=args.development_repo,
            shared_python=args.shared_python,
            development_machine_data_root=None,
            workflow_config=args.workflow_config,
        )
        validate_remote_session_root(
            args.remote_session_root, pi_user=args.pi_user,
            production_repo=args.production_repo, development_repo=args.development_repo,
        )
        if not str(args.operator).strip():
            raise FirmwareWorkflowError("An operator identity is required.")
        validate_remote_session_root(
            str(PurePosixPath(args.firmware_state_path).parent),
            pi_user=args.pi_user, production_repo=args.production_repo,
            development_repo=args.development_repo,
        )
        if args.action == "activate-development" and (
            not args.execute
            or args.attended_confirmation
            != "I CONFIRM MOTOR POWER IS INHIBITED, THE MOTION ENVELOPE IS CLEAR, THE EMERGENCY STOP IS IMMEDIATELY REACHABLE, AND I AM ATTENDING THE PI"
        ):
            raise FirmwareWorkflowError(
                "Development activation requires --execute and exact attended confirmation."
            )
        if args.action != "activate-development" and args.execute:
            raise FirmwareWorkflowError("Execute is valid only for development activation.")
        if args.retest_of is not None and args.action != "roundtrip":
            raise FirmwareWorkflowError("Retest evidence is supported only for the fixed SAFE roundtrip.")
    except (FirmwareWorkflowError, workflow.WorkflowError) as exc:
        print(f"Firmware workflow failed: {exc}", file=sys.stderr)
        return 1

    if args.dry_run:
        target = args.pi_host if "@" in args.pi_host else f"{args.pi_user}@{args.pi_host}"
        print(f"DRY RUN action={args.action}")
        print(f"SSH target: {target}")
        print(f"Development worktree: {args.development_repo}")
        print(f"Protected worktree (read only): {args.production_repo}")
        print(f"Released recovery tag: {args.released_tag}")
        print("HIL profile: SAFE (fixed; no selectors, camera, motion, or pressure)")
        print(f"Firmware state: {args.firmware_state_path}")
        if args.action == "roundtrip":
            print("Mandatory final stage: released restore plus SAFE")
        elif args.action == "restore-released":
            print("Exact action: released restore plus SAFE")
        else:
            print("ATTENDED action: activate development firmware plus SAFE")
        print("No SSH call, flash, or evidence write was performed.")
        return 0
    if shutil.which("ssh") is None:
        print("Firmware workflow failed: ssh is unavailable.", file=sys.stderr)
        return 1

    report = build_local_report()
    report_path: Path | None = None
    try:
        with timing.phase("local_inventory"):
            local = workflow.collect_local_state(REPO_ROOT)
            report["local"] = local
        with timing.phase("pi_preflight"):
            pre_remote = workflow.collect_remote_state(
                pi_host=args.pi_host, pi_user=args.pi_user, identity_file=identity,
                production_repo=args.production_repo, development_repo=args.development_repo,
                shared_python=args.shared_python, development_machine_data_root=None,
                workflow_config=args.workflow_config,
            )
            report["preflight_pi"] = pre_remote
        blockers, _warnings = workflow.classify_status(local, pre_remote)
        development = pre_remote.get("development_worktree") or {}
        if blockers:
            raise FirmwareWorkflowError(
                "General development preflight is blocked: "
                + ", ".join(str(item["code"]) for item in blockers)
            )
        if (
            development.get("state") != "registered_clean"
            or development.get("head") != local.get("head")
            or not development.get("detached")
        ):
            raise FirmwareWorkflowError(
                "Pi development worktree is not clean/detached at exact Windows HEAD."
            )
        with timing.phase("artifact_provenance"):
            provenance = collect_local_artifact_provenance(
                REPO_ROOT, head=str(local["head"]), released_tag=args.released_tag
            )
            report["artifact_provenance"] = provenance
        if args.retest_of is not None:
            with timing.phase("crash_retest_evidence"):
                report["retest_of"] = crash_retest_reference(
                    args.retest_of, pre_remote, provenance["development"]
                )
        with timing.phase("safe_source"):
            report["safe_source_contract"] = firmware_safe_hil.validate_safe_source_contract(REPO_ROOT)
        # Preserve the historical report/stage interval for paired comparisons.
        report["started_at_utc"] = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
        report["timing"] = timing.snapshot()
        report_path = write_report(report, args.output_root)
        workflow_config = pre_remote.get("workflow_config") or {}
        if not workflow_config.get("valid") or not isinstance(workflow_config.get("payload"), Mapping):
            raise FirmwareWorkflowError("Persisted workflow configuration is not valid/hash-bound.")
        production = pre_remote.get("production_worktree") or {}
        pre_invariant = workflow.canonical_sha256(workflow.launch_invariant_payload(pre_remote))
        request = {
            "action": args.action,
            "windows_transaction_id": report["transaction_id"],
            "retest_of_transaction_id": report.get("retest_of", {}).get("transaction_id"),
            "production_repo": args.production_repo,
            "development_repo": args.development_repo,
            "shared_python": args.shared_python,
            "workflow_config": args.workflow_config,
            "workflow_config_canonical_sha256": workflow.canonical_sha256(
                workflow_config["payload"]
            ),
            "remote_session_root": args.remote_session_root,
            "operator": str(args.operator).strip(),
            "port": args.port,
            "expected_commit": local["head"],
            "expected_production_head": production["head"],
            "expected_production_branch": production["branch"],
            "artifact_relative_path": ARTIFACT_RELATIVE_PATH,
            "development_artifact_sha256": provenance["development"]["sha256"],
            "released_tag": args.released_tag,
            "released_tag_commit": provenance["released"]["tag_commit"],
            "released_artifact_sha256": provenance["released"]["sha256"],
            "firmware_state_path": args.firmware_state_path,
        }
        with timing.phase("pi_firmware_transaction"):
            remote_result = run_remote_roundtrip(
                pi_host=args.pi_host, pi_user=args.pi_user, identity_file=identity,
                request=request,
            )
        # Retain the Pi verdict even when the following inventory loses SSH.
        report["remote_roundtrip"] = remote_result
        parent = report.get("retest_of")
        stages = remote_result.get("stages") or []
        if parent and stages:
            elapsed = fault_to_corrected_verdict_ms(parent, stages[0])
            if elapsed is not None:
                report["fault_to_corrected_safe_ms"] = elapsed
        with timing.phase("pi_postflight"):
            post_remote = workflow.collect_remote_state(
                pi_host=args.pi_host, pi_user=args.pi_user, identity_file=identity,
                production_repo=args.production_repo, development_repo=args.development_repo,
                shared_python=args.shared_python, development_machine_data_root=None,
                workflow_config=args.workflow_config,
            )
        post_invariant = workflow.canonical_sha256(workflow.launch_invariant_payload(post_remote))
        report["postflight_pi"] = post_remote
        report["pre_invariant_sha256"] = pre_invariant
        report["post_invariant_sha256"] = post_invariant
        report["completed_at_utc"] = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
        expected_final_role = (
            "development" if args.action == "activate-development" else "released"
        )
        report["status"] = (
            "passed"
            if remote_result.get("status") == "passed"
            and remote_result.get("final_firmware_role") == expected_final_role
            and pre_invariant == post_invariant
            else "failed"
        )
        report["timing"] = timing.snapshot()
        workflow._atomic_json(report_path, report)
        print(f"Firmware {args.action}: {report['status'].upper()}")
        print(f"Final firmware role: {remote_result.get('final_firmware_role')}")
        print(f"Evidence: {report_path}")
        return 0 if report["status"] == "passed" else 2
    except (OSError, ValueError, FirmwareWorkflowError, workflow.WorkflowError,
            firmware_safe_hil.SafeHilValidationError) as exc:
        report["status"] = "failed"
        report["failure"] = str(exc)
        report["timing"] = timing.snapshot()
        report["completed_at_utc"] = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
        try:
            if report_path is None:
                report_path = write_report(report, args.output_root)
            else:
                workflow._atomic_json(report_path, report)
            print(f"Evidence: {report_path}", file=sys.stderr)
        except OSError as evidence_error:
            print(f"Could not write firmware evidence: {evidence_error}", file=sys.stderr)
        print(f"Firmware workflow failed: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
