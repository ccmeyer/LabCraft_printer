"""Exact-commit Pi development firmware sessions and release recovery.

Candidate and release verification use strict plain SAFE. A separate attended
action admits one open-air 2104 pressure test on LC-001. Logs and receipts
live outside both Git worktrees.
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
import threading
import time
from typing import Any, Mapping, Sequence
from uuid import UUID, uuid4

import firmware_safe_hil
import hil_debug_adapter as debug_adapter
import hil_pilot_contract as pilot_contract
import pi_development_workflow as workflow
import pi_hil_session as hil
from pi_hil_session import hil_digest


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


class FirmwareTransportError(FirmwareWorkflowError):
    """SSH lost the reply. Dispatch may already have happened."""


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


def local_pilot_images(commits, tag, head, *, single_candidate=False, pressure_freshness=False, production_service=False,
                       production_action=None,
                       pressure_trains=None, reduced_home=False, staged_home=None, inhibited_pair=False, c01=False, c02=False, app_scope=None):
    if inhibited_pair or c01 or c02 or app_scope:
        pilot_contract.check_inhibited_source(REPO_ROOT, head, _git_text, _git_bytes, c01=c01, c02=c02, app_scope=app_scope)
    if (single_candidate or pressure_freshness or production_service) and list(commits) != [head]:
        raise FirmwareWorkflowError("A single-candidate session requires exactly the synced HEAD")
    def read(revision):
        if (_git_text(REPO_ROOT, "merge-base", revision, head) != revision
                or _git_text(REPO_ROOT, "diff", "--name-only", revision, head, "--", *pilot_contract.PILOT_SAFE_SOURCES)):
            raise FirmwareWorkflowError("Candidate must be in the synced history with the reviewed SAFE handlers")
        return _git_bytes(REPO_ROOT, f"{revision}:{ARTIFACT_RELATIVE_PATH}")
    plan = pilot_contract.pilot_images(commits, read, _git_bytes(REPO_ROOT, f"{tag}:{ARTIFACT_RELATIVE_PATH}"),
                                       production_action=production_action,
                                       single_candidate=single_candidate or pressure_freshness, production_service=production_service,
                                       pressure_trains=pressure_trains, reduced_home=reduced_home, staged_home=staged_home,
                                       inhibited_pair=inhibited_pair, c01=c01, c02=c02, app_scope=app_scope)
    if (plan[0]["sha256"] == pilot_contract.M56_IMAGE and
            (tag != "v1.3.1" or _git_text(REPO_ROOT, "rev-parse", f"{tag}^{{commit}}") != pilot_contract.INHIBITED_TAG_COMMIT)):
        raise FirmwareWorkflowError("M56 requires the pinned v1.3.1 restoration commit")
    return plan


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
    if pilot_contract.reserved_pair_image(_sha256_bytes(released_bytes)):
        raise FirmwareWorkflowError("A reserved bench image cannot be a recovery release")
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


SESSION_SUPPORT = Path(__file__).with_name("pi_hil_session.py").read_text(encoding="utf-8")
RECOVERY_DFU = Path(__file__).with_name("lc001_restore_dfu.py").read_text(encoding="utf-8")
RECOVERY_PAYLOAD = base64.b64encode(RECOVERY_DFU.encode("utf-8")).decode("ascii")
# The lock trial runs the same read-only probe as each live reader, under
# bench custody, without importing an arbitrary checkout or opening the port.
DEBUG_PROBE_SOURCE = Path(debug_adapter.__file__).read_text(encoding="utf-8")
REMOTE_FIRMWARE_ROUNDTRIP = SESSION_SUPPORT + "\n" + DEBUG_PROBE_SOURCE + f"\nimport base64\nRECOVERY_DFU = base64.b64decode('{RECOVERY_PAYLOAD}').decode()\n" + Path(pilot_contract.__file__).read_text(encoding="utf-8") + r'''

import base64
from bisect import bisect_left, bisect_right
from collections import deque
from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import signal
import select
import subprocess
import sys
import tempfile
import threading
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


class HilCleanupUnverified(subprocess.SubprocessError):
    pass


def run(args, *, cwd=None, timeout=30, env=None, text=True, owned_group=False):
    # The detached attended owner receives the Windows heartbeat on stdin.
    # Its helpers take their inputs from arguments, files or the device.
    if owned_group:
        proc = subprocess.Popen(args, cwd=cwd, env=env, text=text, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, start_new_session=True)
        try:
            try:
                stdout, stderr = proc.communicate(timeout=timeout)
            except subprocess.TimeoutExpired:
                for sig in (signal.SIGTERM, signal.SIGKILL):
                    try:
                        os.killpg(proc.pid, sig)
                    except ProcessLookupError:
                        break
                    try:
                        proc.communicate(timeout=5)
                    except subprocess.TimeoutExpired:
                        continue
                    try:
                        os.killpg(proc.pid, 0)
                    except ProcessLookupError:
                        break
                else:
                    raise HilCleanupUnverified(f"Owned HIL process group {proc.pid} did not stop")
                raise
            return subprocess.CompletedProcess(args, proc.returncode, stdout, stderr)
        finally:
            proc.stdout.close()
            proc.stderr.close()
            proc.poll()
    return subprocess.run(
        list(args), cwd=cwd, stdin=subprocess.DEVNULL, capture_output=True, text=text, check=False,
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
        "flash_and_test.sh", "run_selftest.py", "attended_pressure.py", "run_fw_hil_windows", "dfu-util",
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
    development = Path(request.get("trusted_root", request["development_repo"]))
    shell = "hil/flash_and_test.sh" if "trusted_root" in request else "firmware/hil/flash_and_test.sh"
    return [
        "bash", str(development / shell),
        "--bin", str(artifact),
        "--dfu-script", str(development / "FreeRTOS-interface" /
                            ("lc001_restore_dfu.py" if request.get("recovery_of") and not request.get("motion_recovery") else "dfu_update.py")),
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


def pin_image(directory, data, digest):
    if sha_bytes(data) != digest:
        raise RuntimeError("Firmware changed before immutable staging")
    directory.mkdir(exist_ok=True)
    path = directory / (digest + ".bin")
    if not path.exists():
        with path.open("xb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
    if sha_file(path) != digest:
        raise RuntimeError("Pinned image does not match its digest")
    return path


def pilot_guard_hashes(production):
    if production.resolve() != HIL_PRODUCTION_CHECKOUT:
        raise RuntimeError("Pilot lock inventory requires the protected printer checkout")
    return {name: sha_file(production / name) if (production / name).is_file() else None
            for name in PILOT_GUARD_FILES}


def bench_control(request, action):
    helper = Path("/usr/local/libexec/labcraft-lc001-bench.py")
    info = helper.lstat()
    if (not helper.is_file() or helper.is_symlink() or info.st_uid != 0 or info.st_mode & 0o022
            or sha_file(helper) != request["bench_sha256"]):
        raise RuntimeError("Installed LC-001 bench helper differs from the reviewed bytes")
    result = run(["sudo", "-n", "/usr/bin/python3", "-I", "-B", str(helper), action,
                  str(UUID(request.get("recovery_of") or request["windows_transaction_id"]))], timeout=90)
    if result.returncode:
        raise RuntimeError(f"LC-001 bench {action} failed: {result.stderr.strip()}")
    return json.loads(result.stdout)


def water_prior_inventory(boot):
    db = hil_control_root() / "sessions.sqlite"
    with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True)) as conn:
        return water_predecessor(conn, boot)


def inhibited_observer_preflight(commit, checkout):
    development = Path(PRINT_CHECKOUT)
    if (not re.fullmatch("[0-9a-f]{40}", commit)
            or checkout != {"head": commit, "branch": None, "status": []}):
        raise ValueError("CP2102 preflight requires the clean detached bench revision")
    image = sha_bytes(git_bytes(development, commit + ":firmware/artifacts/LabCraft_firmware.bin"))
    water = water_lock_review(development, commit, image, git_text, git_bytes)
    if water:
        return dict(commit=commit, adapter=probe_debug_adapter(PRINT_PYTHON), water_stage=water)
    if image not in monitored_images():
        raise ValueError("Unexpected CP2102 preflight image")
    apps = [scope for scope in APP_SCOPES if app_parent(scope) is not None]
    pins = [scope for scope, pin in (("c01", C01_PARENT), ("c02", C02_PARENT),
                                     ("pair", INHIBITED_PARENT)) if pin is not None] + apps
    if not pins:
        check_inhibited_stage(development, commit, git_text, image=image)
    else:
        # C01 through C04, D12 and D03 use identical bytes. Only an exclusive pin selects the workflow.
        scope = pins[0]
        expected = app_build(apps[0])[0] if apps else INHIBITED_IMAGE if scope == "pair" else C01_IMAGE
        if len(pins) != 1 or image != expected:
            raise ValueError("Conflicting CP2102 trial")
        check_inhibited_source(development, commit, git_text, git_bytes, c01=scope == "c01",
                               c02=scope == "c02", app_scope=scope if apps else None)
    return dict(commit=commit, adapter=probe_debug_adapter(PRINT_PYTHON))


def prepare_pilot(request, production, development, session, released_bytes):
    commit = request["expected_commit"]
    if request.get("bench_mode"):
        if request["bench_sha256"] != sha_bytes(git_bytes(development, f"{commit}:tools/lc001_bench.py")):
            raise RuntimeError("Bench policy differs from synced development commit")
        bench_control(request, "status")
    else:
        for relative, installed in pilot_guard_hashes(production).items():
            expected = git_bytes(development, f"{commit}:{relative}")
            if installed != sha_bytes(expected):
                raise RuntimeError(f"Deployed lock coverage is unqualified: {relative}")
    scope = monitored_scope(request)
    app_scope = scope if scope in APP_SCOPES else None
    if scope:
        check_inhibited_request(request)
        check_inhibited_source(development, commit, git_text, git_bytes, c01="c01" in request,
                               c02="c02" in request, app_scope=app_scope)
    candidates = request["pilot_candidates"]
    commits = [row["commit"] for row in candidates]
    def read_candidate(revision):
        # Only immutable ancestors of the exact synced commit are eligible.
        if (git_text(development, "merge-base", revision, commit) != revision
                or git_text(development, "diff", "--name-only", revision, commit, "--", *PILOT_SAFE_SOURCES)):
            raise ValueError("Candidate is outside the synced pilot history")
        return git_bytes(development, f'{revision}:{request["artifact_relative_path"]}')
    if pilot_images(commits, read_candidate, released_bytes,
                    production_action=production_action(request),
                    single_candidate=bool(app_scope or "c02" in request or request.get("pressure_freshness_id") or request.get("attended_2104_id") or
                                          request.get("attended_2002_id") or request.get("attended_2019_id") or request["action"] in WATER96_ACTIONS or
                                          request.get("attended_regulators_id") or request["action"] in APP_PRESSURE or idle_session_id(request)),
                    production_service=bool(request.get("production_service_id")),
                    inhibited_pair="inhibited_pair" in request, c01="c01" in request, c02="c02" in request, app_scope=app_scope,
                    pressure_trains=request.get("pressure_trains", 1) if request.get("attended_2104_id") else None,
                    reduced_home=request.get("reduced_home", False), staged_home=request.get("staged_home")) != candidates:
        raise ValueError("Pi candidate provenance differs from Windows")
    for row in candidates:
        pin_image(session / "images", read_candidate(row["commit"]), row["sha256"])
    return pin_runner(development, commit, session, bench=request.get("bench_mode"), wired=request.get("bench_mode"),
                      attended=request["action"] in ATTENDED_FIXTURES, service=bool(request.get("production_service_id")))


def pin_runner(development, commit, session, *, bench, wired=False, attended=False, service=False):
    trusted = session / "runner"
    for relative in ("firmware/hil/flash_and_test.sh", "FreeRTOS-interface/dfu_update.py", "tools/run_selftest.py",
                     "tools/firmware_state.py", "tools/firmware_safe_hil.py", "tools/__init__.py", "tools/pi_hil_session.py",
                     *(("tools/service_motion.py", "tools/qualification/manifests/motion_envelope_service_v1.json", "tools/attended_pressure.py", "tools/pressure_cadence_report.py", "tools/motion_completion_report.py") if attended else ()),
                     *(("tools/hil_pilot_contract.py",) if attended or service else ()),
                     *(("tools/lc001_bench.py",) if bench else ()),
                     *(("tools/lc001_restore_dfu.py",) if wired else ())):
        dest = trusted / relative.removeprefix("firmware/")
        dest.parent.mkdir(parents=True, exist_ok=True)
        with dest.open("xb") as out:
            out.write(git_bytes(development, f"{commit}:{relative}"))
    return trusted


def verify_session_target(config, request):
    if json.loads(Path(request["workflow_config"]).read_bytes()) != config:
        raise RuntimeError("Persisted development workflow binding changed during the session")
    root = Path(config["development_machine_data_root"])
    marker = json.loads((root / "development_store.json").read_bytes())
    active = json.loads((root / "active_machine.json").read_bytes())
    uid = str(UUID(request["machine_uuid"]))
    identity = json.loads((root / "machines" / uid / "metadata/machine_identity.json").read_bytes())
    if (marker["store_id"] != config["development_store_id"]
            or (active["schema_name"], active["schema_version"]) != ("labcraft.active_machine", 2)
            or (identity["schema_name"], identity["schema_version"]) != ("labcraft.machine_identity", 1)
            or any(record["machine_uuid"] != uid or record["machine_id"] != config["machine_id"]
                   for record in (active, identity))):
        raise RuntimeError("Development printer identity differs from the session binding")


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


def collector_env():
    """Only the supervisor can add a startup flag or a permit for this child."""
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
    for key in ("LABCRAFT_PASSIVE_STARTUP", "LABCRAFT_DFU_PERMIT", "LABCRAFT_SERVICE_PERMIT",
                "LABCRAFT_APP_MCU_PERMIT", "LABCRAFT_INHIBITED_PERMIT", "LABCRAFT_MOTION_PERMIT", "LABCRAFT_PRESSURE_PERMIT"):
        env.pop(key, None)
    return env


def run_stage(request, *, role, artifact, session, permit=None, device_witness=None, expected_stamp=None,
              collector_only=False):
    stage_dir = session / role
    stage_dir.mkdir(parents=True, exist_ok=False)
    pressure = collector_only and role == "pressure-freshness" and bool(request.get("pressure_freshness_id"))
    raw_path = stage_dir / ("pressure-report.json" if pressure else "safe-report.json")
    if collector_only:
        app_witness = ((request.get("action") in APP_PRESSURE and role == request["action"] + "-witness"
                        and fixture_grant(request["action"], request)) or
                       (role == "app-mcu-witness" and request.get("app_mcu_id")) or
                       (role == "attended-regulators-witness" and request.get("attended_regulators_id")) or
                       (role == "production-service-witness" and request.get("production_service_id")))
        inhibited_safe = bool(request.get("inhibited_pair") and role in {
            "inhibited-restart", "inhibited-item-1-witness", "inhibited-item-2-witness"})
        if "c01" in request or monitored_scope(request) in APP_SCOPES:
            inhibited_safe = role == "inhibited-item-1-witness"
            if not inhibited_safe:
                raise ValueError("A single monitored suite permits only its closing SAFE witness")
        if inhibited_safe:
            check_inhibited_request({k: v for k, v in request.items() if k != "trusted_root"})
        if permit is not None or not (inhibited_safe or app_witness or pressure or (role == "same-image-retest" and request.get("comparison_leg") == 3)):
            raise ValueError("Invalid collector-only stage")
        command = [request["shared_python"], "-u", str(Path(request["trusted_root"]) / "tools/run_selftest.py"),
                   "--port", request["port"], "--baud", "115200", "--profile", "SAFE", "--checkpoint-reset",
                   "--timeout-ms", "120000", "--progress-timeout-ms", "30000", "--activity-timeout-ms", "120000",
                   "--status-only-timeout-ms", "10000", "--out", str(raw_path)]
        if pressure:
            command.append("--pressure-freshness-suite")
    else:
        command = stage_command(request, artifact=artifact, stage_dir=stage_dir)
    if "FULL" in command or any("selector" in item or "camera" in item for item in command):
        raise RuntimeError("Internal refusal: generated command is not plain SAFE.")
    env = collector_env()
    env["PATH"] = str(Path(request["shared_python"]).parent) + os.pathsep + env.get("PATH", "")
    digest = sha_file(artifact)
    passive_startup = (role == "candidate-1" and not collector_only and pressure_profile(
        request["action"], digest, production_service=bool(request.get("production_service_id"))
    )["candidate_waits_for_idle_status"])
    if collector_only and role == "inhibited-restart":
        passive_startup = True
    if passive_startup and expected_stamp is None:
        raise ValueError("Missing candidate SAFE build identity")
    if passive_startup:
        env["LABCRAFT_PASSIVE_STARTUP"] = "1"
    if permit:
        env["LABCRAFT_DFU_PERMIT"] = permit
    if request.get("bench_mode"):
        env["LABCRAFT_LC001_BENCH"] = "1"
        command = ["/usr/bin/setpriv", "--no-new-privs", "--", *command]
    runner_root = Path(request.get("trusted_root", request["development_repo"]))
    started = now()
    begin = time.monotonic_ns()
    log_path = stage_dir / "supervisor-output.log"
    stage = {
        "role": role,
        "status": "failed",
        "started_at_utc": started,
        "artifact_path": str(artifact),
        "artifact_sha256": digest,
        "command": command,
        "exit_code": None,
        "log_path": str(log_path),
        "safe_validation": None,
        "safe_validation_error": None,
    }
    try:
        result = run(command, cwd=runner_root, timeout=300, env=env, owned_group=True)
        stage["exit_code"] = result.returncode
        log_path.write_text(result.stdout + result.stderr, encoding="utf-8", newline="\n")
        stage["log_sha256"] = sha_file(log_path)
        validate_begin = time.monotonic_ns()
        try:
            if pressure:
                data = raw_path.read_bytes()
                raw = json.loads(data)
                # Preserve measured values in the Windows receipt even on a failed case.
                stage["pressure_report"] = raw
                stage["pressure_validation"] = dict(pressure_freshness_evidence(raw), report_sha256=sha_bytes(data))
            else:
                validation_result = run(
                    [request["shared_python"],
                     str(runner_root / "tools/firmware_safe_hil.py"),
                     "--report", str(raw_path)],
                    cwd=runner_root, timeout=30, env=env,
                )
                if validation_result.returncode == 0:
                    stage["safe_validation"] = json.loads(validation_result.stdout)
                else:
                    stage["safe_validation_error"] = (validation_result.stdout + validation_result.stderr).strip()
        finally:
            stage["validation_ms"] = (time.monotonic_ns() - validate_begin) / 1e6
    except (OSError, KeyError, TypeError, ValueError, subprocess.SubprocessError) as exc:
        stage["error"] = str(exc)
        if isinstance(exc, HilCleanupUnverified):
            stage["cleanup_unverified"] = True
    captured = collector_evidence(raw_path)
    stage["collector_evidence"] = captured
    checkpoint = raw_path.with_name(raw_path.name + ".reset.json")
    if checkpoint.is_file():
        # Available even if the collector lost serial before its final report.
        stage["reset_checkpoint"] = collector_evidence(checkpoint)
    validation = stage.get("pressure_validation") if pressure else stage["safe_validation"]
    if (stage["exit_code"] == 0 and captured["status"] == "captured"
            and isinstance(validation, dict) and validation.get("status") == "passed"
            and validation.get("report_sha256") == captured["sha256"]
            and "reset_checkpoint" not in stage
            and captured["reset_report"] is None and captured["host_handshake_complete"]
            and not captured["failed_host_checks"]):
        stage["status"] = "passed"
    if expected_stamp is not None:
        try:
            if not collector_only:
                stage["rom_identity"] = device_witness()
            raw = raw_path.read_bytes()
            if sha_bytes(raw) != captured.get("sha256"):
                raise ValueError("SAFE evidence changed before identity verification")
            payload = json.loads(raw)
            if payload.get("aborted") is True and not any(row.get("test_id") == 1006 for row in payload["results"]):
                stage["build_witness_interrupted"] = True
            stage["live_build_stamp"] = pilot_live_stamp(payload, expected_stamp)
            if passive_startup:
                check, = [c for c in payload["host_checks"] if c["name"] == "passive_startup_status"]
                stage["passive_startup"] = check
                if role == "inhibited-restart":
                    verify_passive_startup(check, payload["run_id"])
                else:
                    verify_candidate_startup(stage, payload["run_id"])
        except (ValueError, TypeError, KeyError, OSError) as exc:
            stage.update(status="failed", identity_error=str(exc))
    try:
        stage["shell_phase_ms"] = shell_phase_ms(stage_dir / "phase-clock.tsv")
    except (OSError, ValueError, OverflowError) as exc:
        stage["timing_error"] = str(exc)
    stage["duration_ms"] = (time.monotonic_ns() - begin) / 1e6
    stage["completed_monotonic_s"] = time.monotonic()
    stage["pi_boot_id"] = pi_boot_id()
    stage["completed_at_utc"] = now()
    # This attempt's evidence must outlive the next reset and the SSH client.
    if not collector_only:
        atomic_json(stage_dir / "stage.json", stage)
    return stage


def check_interrupted_parent(request, parent):
    """Reopen the prior evidence under custody without starting either app."""
    original = parent["report"]
    archived = hil_archived_start(original)
    check_stranded_array(original, archived_start=archived)
    prior = Path(request["remote_session_root"]).resolve() / request["recovery_of"]
    path = prior / "roundtrip.json"
    saved = prior / "request.json"
    if (path.resolve() != path or saved.resolve() != saved or str(path) != original["report_path"]
            or sha_file(path) != request["rack_inspection"]["report_sha256"]):
        raise RuntimeError("Changed interrupted array receipt")
    if archived:
        hil_check_start_files(prior)
    old = json.loads(saved.read_bytes())
    if (hil_digest(session_grant(old, replay_array=True)) != parent["request_digest"]
            or original["stages"][0]["artifact_sha256"] != old["development_artifact_sha256"]
            or old["windows_transaction_id"] != request["recovery_of"] or old["action"] != "attended-array"
            or any(old[k] != request[k] for k in (
                "expected_commit", "expected_production_head", "expected_production_branch", "development_repo",
                "development_artifact_sha256", "workflow_config", "shared_python", "remote_session_root"))):
        raise RuntimeError("Interrupted array grant or checkout changed")


def execute_firmware(request, owner):
    production = Path(request["production_repo"]).resolve()
    development = Path(request["development_repo"]).resolve()
    shared_python = Path(request["shared_python"]).resolve()
    workflow_config = Path(request["workflow_config"]).resolve()
    remote_root = Path(request["remote_session_root"]).resolve()
    session_id = owner.id
    envelope = request["action"] == "attended-2019"
    motion = envelope or request["action"] == "attended-2002"
    water96 = request["action"] in WATER96_ACTIONS
    printing = request["action"] == "attended-array"
    calibration = printing or request["action"] == "attended-calibration"
    pickup = calibration or request["action"] == "attended-pickup"
    app_pressure = request["action"] in APP_PRESSURE
    scope = monitored_scope(request)
    water_pilot = None
    app_scope = scope if scope in APP_SCOPES else None
    regulators = request["action"] == "attended-regulators"
    attended = request["action"] in ATTENDED_FIXTURES
    service = bool(request.get("production_service_id"))
    idle = bool(idle_session_id(request))
    pilot = attended or request["action"] == "safe-pilot"
    comparison_leg = request.get("comparison_leg")
    probe_key = (request["action"].replace("-", "_") if app_pressure or app_scope or "c02" in request else
                 request["action"].replace("attended-", "operator_") if water96 else
                 "attended_regulators" if regulators else "production_service" if service else "app_mcu" if idle else "attended_2019" if envelope else "attended_2002" if motion else "attended_2104" if attended else
                 "pressure_freshness" if request.get("pressure_freshness_id") else
                 "same_image_retest" if comparison_leg == 3 else None)
    single_roundtrip = comparison_leg is not None or probe_key is not None
    motion_recovery = bool(request.get("motion_recovery"))
    wired = (pilot or motion_recovery) and request.get("pilot_target_policy") == LC001_WIRED_POLICY
    bench_recovery = bool(request.get("recovery_of"))
    session = remote_root / session_id
    session.mkdir(parents=True, exist_ok=False)
    report_path = session / "roundtrip.json"
    report = {
        "schema_name": "labcraft.pi_development_firmware_remote_roundtrip",
        "schema_version": 1,
        "transaction_id": session_id,
        "windows_transaction_id": request.get("windows_transaction_id"),
        "lease": {"pi_boot_id": owner.boot, "expires_at_boottime_s": owner.expires,
                  "recovery_reserve_s": owner.reserve, "lock_acquire_ms": owner.lock_acquire_ms},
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
        verify_session_target(workflow_payload, request)
        if app_pressure:
            # Only import from the just-verified detached checkout. Compare the
            # Windows plan before flashing, never execute request-supplied steps.
            sys.dont_write_bytecode = True
            sys.path.insert(0, str(development))
            from tools.qualification.hil import attended as pressure_trials
            pressure_trial = pressure_trials.select(request["action"])
            expected_plan = json.dumps(pressure_trial.identity(), sort_keys=True)
            if json.dumps(request.get("hil_pressure"), sort_keys=True) != expected_plan:
                raise ValueError("Windows and Pi pressure plans differ")
        if water96:
            sys.dont_write_bytecode = True
            sys.path.insert(0, str(development))
            from tools import operator_print as print_session
            if workflow_payload["development_store_id"] != print_session.PRINT_STORE:
                raise ValueError("Operator print store differs from the confirmed fixture")
            print_session.geometry(Path(workflow_payload["development_machine_data_root"]))
            print_session.desktop_environment()
        def check_pickup_rack():
            if pickup or (motion_recovery and request.get("attended_confirmation") in (PICKUP_RECOVERY, CALIBRATION_RECOVERY, ARRAY_RECOVERY)):
                folder = Path(workflow_payload["development_machine_data_root"]) / "machines" / request["machine_uuid"] / "metadata"
                pending = folder / "rack-transfer.pending"
                if folder.is_dir() and folder.resolve() == folder:
                    try:
                        pending.lstat()
                    except FileNotFoundError:
                        return
                raise ValueError("Unverified rack clearance. Preserve the transfer record for recovery.")
        check_pickup_rack()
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
        dev_artifact = pin_image(session / "images", dev_tracked, request["development_artifact_sha256"])
        release_artifact = pin_image(session / "images", release_tag_bytes, request["released_artifact_sha256"])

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
        saved_request = dict(request)
        if monitored_scope(request):
            saved_request.pop("attended_confirmation")
            saved_request["grant_sha256"] = hil_digest(candidate_grant(request, 1))
        atomic_json(request_path, saved_request)
        if pilot:
            started = time.monotonic_ns()
            try:
                runner = prepare_pilot(request, production, development, session, release_tag_bytes)
            finally:
                report["preflight"]["pilot_preparation_ms"] = (time.monotonic_ns() - started) / 1e6
        elif bench_recovery:
            if sha_bytes(RECOVERY_DFU.encode()) != request["recovery_dfu_sha256"]:
                raise RuntimeError("Attended recovery helper differs from the reviewed controller commit")
            runner = pin_runner(development, request["expected_commit"], session, bench=True, wired=motion_recovery)
            if not motion_recovery:
                with (runner / "FreeRTOS-interface/lc001_restore_dfu.py").open("xb") as out:
                    out.write(RECOVERY_DFU.encode())
        else:
            runner = development
        stage_request = dict(request, trusted_root=str(runner)) if pilot or bench_recovery else request
        sys.path.insert(0, str(runner / "tools"))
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
        if bench_recovery:
            inspected = request.get("rack_inspection")
            if (state_before is None or state_before.role != ("development" if inspected else "recovery-required") or
                    state_before.payload["flash_transaction_id"] != request["recovery_of"] or
                    state_before.payload["previous_known_good_released"]["artifact_sha256"] != request["released_artifact_sha256"]):
                raise RuntimeError("Recovery does not own the original failed firmware transition")
            if inspected:
                original = owner.interrupted_array
                prior = state_before.payload
                candidate = original["stages"][0]
                if (report["firmware_state_before"] != original["firmware_state_after"]
                        or prior["machine_id"] != workflow_payload["machine_id"]
                        or prior["source_commit"] != request["expected_commit"]
                        or prior["artifact_sha256"] != request["development_artifact_sha256"]
                        or prior["flash_evidence_sha256"] != candidate["log_sha256"]
                        or prior["safe_evidence_sha256"] != candidate["collector_evidence"]["sha256"]
                        or any(sha_file(Path(prior[k + "_path"])) != prior[k + "_sha256"]
                               for k in ("artifact", "safe_evidence", "flash_evidence"))):
                    raise RuntimeError("Interrupted array candidate state or evidence changed")
        if pilot:
            if state_before is None or state_before.role != "released":
                raise RuntimeError("Pilot entry requires verified released firmware")
            baseline = state_before.payload
            if getattr(owner, "previous_comparison_state", None) and owner.previous_comparison_state != state_before.sha256:
                raise RuntimeError("Released state changed between benchmark roundtrips")
            if (baseline["machine_id"] != workflow_payload["machine_id"]
                    or baseline["source_commit"] != tag_commit
                    or baseline["artifact_sha256"] != sha_file(release_artifact)
                    or any(sha_file(Path(baseline[k + "_path"])) != baseline[k + "_sha256"]
                           for k in ("artifact", "safe_evidence", "flash_evidence"))):
                raise RuntimeError("Released baseline identity or evidence differs")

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

        fixture_offered = False
        development_stage = None
        released_stage = None
        action = request["action"]
        def stage(role, artifact, request_id, digest):
            owner.attendance_phase = role
            if request.get("bench_mode"):
                report.setdefault("bench_stage_admission", []).append(bench_control(request, "status"))
            if sha_file(artifact) != digest:
                raise RuntimeError("Staged image differs from the granted SHA-256")
            token = owner.dfu_permit(request_id, artifact, digest, strict=pilot or bench_recovery, lc001_wired=wired,
                                     motion_predecessor=request["development_artifact_sha256"] if motion_recovery else None)
            needs_options = monitored_scope(request) is not None and request_id == "candidate-1"

            def observation():
                row = owner.conn.execute("SELECT evidence FROM lc001_watchdog_v1 WHERE session=? AND request=?",
                                         (owner.id, request_id)).fetchone()
                return json.loads(row[0]) if row and row[0] else None

            def witness():
                row = owner.conn.execute("SELECT serial,usb_path FROM dfu_permits WHERE session=? AND request=? AND used=1",
                                         (owner.id, request_id)).fetchone()
                if not row or not all(row):
                    raise ValueError("Missing bound ROM DFU identity")
                identity = {"serial": row[0], "usb_path": row[1]}
                if wired:
                    readback = owner.conn.execute("SELECT expected,observed,devnum,refusal FROM lc001_readbacks "
                                                  "WHERE session=? AND request=?", (owner.id, request_id)).fetchone()
                    if not readback or readback[0] != readback[1] or not readback[2] or readback[3]:
                        raise ValueError("Missing verified LC-001 predecessor readback")
                    identity.update(policy=LC001_WIRED_POLICY, predecessor_sha256=readback[1], devnum=readback[2])
                if needs_options:
                    identity["watchdog_option"] = observation()
                    check_watchdog_option(identity["watchdog_option"], owner.id, owner.boot, identity["devnum"],
                                          digest, identity["predecessor_sha256"])
                return identity

            result = run_stage(stage_request, role=role, artifact=artifact, session=session, permit=token,
                               device_witness=witness,
                               expected_stamp=pilot_build_stamp(artifact.read_bytes()) if pilot or bench_recovery else None)
            if needs_options and result["status"] != "passed":
                result["watchdog_attempt"] = observation()
                atomic_json(session / role / "stage.json", result)
            return result

        def publish_passed(result, role, artifact, commit, digest):
            safe_report = session / result["role"] / "safe-report.json"
            flash_log = Path(result["log_path"])
            if (result["artifact_sha256"] != digest or sha_file(artifact) != digest
                    or sha_file(safe_report) != result["collector_evidence"]["sha256"]
                    or sha_file(flash_log) != result["log_sha256"]):
                raise RuntimeError("Firmware or test evidence changed before installed-state publication")
            transition(role, artifact, commit, flash_log, safe_report)

        def candidate(binding, role):
            verify_session_target(workflow_payload, request)
            commit, digest = binding
            artifact = session / "images" / (digest + ".bin")
            if (sha_file(artifact) != digest or relevant_processes()
                    or (current_state and firmware_state.load_state(state_path).sha256 != current_state.sha256)):
                raise RuntimeError("Candidate admission lost image, exclusive control or firmware-state continuity")
            transition("recovery-required", artifact, commit, request_path, request_path)
            development_stage = {"role": role}
            try:
                development_stage = stage(role, artifact, role if pilot else "candidate", digest)
                if development_stage.get("status") == "passed":
                    publish_passed(development_stage, "development", artifact, commit, digest)
            except Exception as exc:
                development_stage.update(status="failed", error=str(exc))
            return development_stage

        def restore():
            nonlocal current_state
            released_stage = {"role": "released-restore"}
            try:
                if development_stage and development_stage.get("cleanup_unverified"):
                    raise RuntimeError("Unable to verify the previous HIL process group stopped")
                if wired:
                    refusal = owner.conn.execute("SELECT refusal FROM lc001_readbacks WHERE session=? AND refusal IS NOT NULL",
                                                 (owner.id,)).fetchone()
                    if refusal:
                        raise RuntimeError("LC-001 target lost; attended recovery required: " + refusal[0])
                prior_identity = ("SELECT 1 FROM lc001_readbacks WHERE session=? AND observed=expected AND refusal IS NULL"
                                  if wired else "SELECT 1 FROM dfu_permits WHERE session=? AND serial IS NOT NULL")
                if pilot and not owner.conn.execute(prior_identity, (owner.id,)).fetchone():
                    raise RuntimeError("No verified controller identity for automated recovery")
                if water_pilot is not None:
                    water_pilot.before_restore()
                def check_restore_custody():
                    verify_session_target(workflow_payload, request)
                    if monitored_scope(request) and (pi_boot_id() != owner.boot or
                            worktree_state(production) != production_state or worktree_state(development) != development_state):
                        raise RuntimeError("Lost Pi or checkout custody before inhibited recovery")
                    if relevant_processes() or sha_file(release_artifact) != request["released_artifact_sha256"]:
                        raise RuntimeError("Competing process or changed release artifact before restoration")
                    if current_state is not None and firmware_state.load_state(state_path).sha256 != current_state.sha256:
                        raise RuntimeError("Durable firmware state changed under the session lock")

                check_restore_custody()
                transition("recovery-required", release_artifact, tag_commit, request_path, request_path)
                if fixture_offered:
                    import service_motion
                    stage_name = "print-recovery" if water96 else "recovery"
                    report["operator_handoff" if water96 else "motion_handoff"] = service_motion.wait_for_operator(owner.conn, owner.id, 0, stage_name)
                    check_restore_custody()
                check_pickup_rack()
                released_stage = stage("released-restore", release_artifact, "close", owner.release[1])
                if released_stage.get("status") == "passed":
                    publish_passed(released_stage, "released", release_artifact, tag_commit, owner.release[1])
            except Exception as exc:
                released_stage.update(status="failed", error=str(exc))
            return released_stage

        def dispatch_candidate(index):
            nonlocal development_stage
            binding = owner.candidates[index]
            role = f"candidate-{len(report['stages']) + 1}" if pilot else "development"
            try:
                development_stage = owner.execute(role if pilot else "candidate", "candidate", binding,
                                                  lambda: candidate(binding, role), timeout_s=340)
            except Exception as exc:
                development_stage = {"role": role, "status": "failed", "error": str(exc)}
            report["stages"].append(development_stage)
            development_stage["source_commit"] = binding[0]
            if probe_key and not monitored_scope(request) and development_stage.get("status") == "passed":
                retest_start = time.monotonic_ns()
                first = report[probe_key] = same_image_retest(binding)
                if probe_key == "attended_2104" and request.get("pressure_trains", 1) > 1:
                    first["additional_trains"] = []
                    for ordinal in range(2, request["pressure_trains"] + 1):
                        if first["status"] != "passed":
                            break
                        trial = same_image_retest(binding, ordinal)
                        first["additional_trains"].append(trial)
                        if trial["status"] != "passed":
                            first.update(status="failed", error=f"Stopped at pressure train {ordinal}")
                report["retest_excluded_ms"] = (time.monotonic_ns() - retest_start) / 1e6

        def dispatch_inhibited(index):
            nonlocal water_pilot
            scope = monitored_scope(request)
            powered = scope == "c02"
            name = "inhibited-pair.json" if scope == "inhibited_pair" else scope + ".json"
            count = len(request[scope]["plan"]["items"])
            pair = report[probe_key] = dict(status="failed", items=[{"status": "skipped"} for _ in range(count)])
            try:
                sys.dont_write_bytecode = True
                sys.path.insert(0, str(development))
                sys.path.insert(0, str((development if scope == "d04" else runner) / "FreeRTOS-interface"))
                from tools.qualification.hil import inhibited

                if scope == "d04":
                    pair.pop("items")
                    from tools.qualification.hil.d04_launcher import Pilot
                    if index != 0 or water_pilot is not None or not attended or not wired:
                        raise ValueError("Expected one attended Water item")
                    water_pilot = Pilot(owner, request, session, bench_control)
                elif app_scope:
                    from tools.qualification.hil.app_qualification import verify_predecessor
                    verify_predecessor(owner.conn, owner.id, owner.boot, request[scope]["plan"])
                elif powered:
                    from tools.qualification.hil.c02 import verify_predecessor
                    verify_predecessor(owner.conn, owner.id, owner.boot)

                def continuity(before):
                    bench_control(request, "status")
                    verify_session_target(workflow_payload, request)
                    if (worktree_state(production) != production_state or worktree_state(development) != development_state
                            or pi_boot_id() != owner.boot or relevant_processes()
                            or firmware_state.load_state(state_path).sha256 != current_state.sha256
                            or sha_file(release_artifact) != owner.release[1]
                            or sha_file(dev_artifact) != owner.candidates[0][1]
                            or any(sha_file(Path(current_state.payload[k + "_path"])) != current_state.payload[k + "_sha256"]
                                   for k in ("artifact", "safe_evidence", "flash_evidence"))):
                        raise ValueError("Lost qualification checkout, image, process or target custody")
                    if before:
                        if current_state.role != "released" or current_state.sha256 != request[monitored_scope(request)]["released_state"]:
                            raise ValueError("Released state differs from qualification preflight")
                    else:
                        permits = owner.conn.execute("""SELECT p.request,p.used,p.sha,p.serial,p.usb_path,r.expected,r.observed,
                            r.refusal,r.devnum,w.evidence FROM dfu_permits p LEFT JOIN lc001_readbacks r
                            ON (p.session,p.request)=(r.session,r.request) LEFT JOIN lc001_watchdog_v1 w
                            ON (p.session,p.request)=(w.session,w.request) WHERE p.session=?""", (owner.id,)).fetchall()
                        target = development_stage["rom_identity"]
                        if (current_state.role != "development" or current_state.payload["flash_transaction_id"] != owner.id
                                or current_state.payload["artifact_sha256"] != owner.candidates[0][1]
                                or permits != [("candidate-1", 1, owner.candidates[0][1],
                                    target["serial"], "3-1", owner.release[1], owner.release[1], None,
                                    target["devnum"], json.dumps(target["watchdog_option"], sort_keys=True))]):
                            raise ValueError("Qualification transfer or installation changed")
                    return current_state.sha256

                def install():
                    dispatch_candidate(index)
                    return development_stage

                def collect(role):
                    result = run_stage(stage_request, role=role, artifact=dev_artifact, session=session,
                                       expected_stamp=request["pilot_candidates"][0]["build_stamp"], collector_only=True)
                    if result.get("cleanup_unverified"):
                        development_stage["cleanup_unverified"] = True
                    return result

                if scope == "d04":
                    try:
                        water_pilot.dispatch(workflow_payload, dev_artifact.read_bytes(), state_before,
                                             continuity, install, collect)
                    finally:
                        pair.update(water_pilot.evidence())
                    return

                def child(target, token):
                    env = collector_env()
                    env["LABCRAFT_LC001_BENCH"] = "1"
                    if app_scope:
                        env.update(QT_QPA_PLATFORM="offscreen", XDG_CACHE_HOME=str(target / "cache"),
                                   XDG_CONFIG_HOME=str(target / "config"), XDG_DATA_HOME=str(target / "data"),
                                   LABCRAFT_QUALIFICATION_APP_PERMIT=token)
                        entry = ("import os,sys; sys.path[:0]=[sys.argv[1],os.path.join(sys.argv[1],'FreeRTOS-interface')]; "
                                 "from tools.qualification.hil.inhibited import app_child; "
                                 "sys.exit(app_child(sys.argv[2],os.environ.pop('LABCRAFT_QUALIFICATION_APP_PERMIT')))")
                    elif powered:
                        env["LABCRAFT_C02_PERMIT"] = token
                        entry = ("import sys; sys.path.insert(0,sys.argv[1]); "
                                 "from tools.qualification.hil.c02 import collect; sys.exit(collect(sys.argv[2]))")
                    else:
                        env["LABCRAFT_INHIBITED_PERMIT"] = token
                        entry = ("import os,sys; sys.path.insert(0,sys.argv[1]); "
                                 "from tools.qualification.hil.inhibited import service_child; "
                                 "sys.exit(service_child(sys.argv[2],os.environ.pop('LABCRAFT_INHIBITED_PERMIT')))")
                    proc = run(["/usr/bin/setpriv", "--no-new-privs", "--", request["shared_python"],
                                "-I", "-B", "-c", entry, str(development), owner.id],
                               env=env, cwd=target, owned_group=True, timeout=D12_WORKER_S if app_scope == "d12" else 340 if app_scope else 400 if powered else 180)
                    (target / "collector.log").write_text(proc.stdout + proc.stderr, encoding="utf-8")
                    if proc.returncode:
                        raise ValueError(f"{scope} collector stopped")

                def save():
                    atomic_json(session / name, pair)

                inhibited.exercise(owner, request, session, pair, released=state_before,
                                   install=install, continuity=continuity,
                                   collect=collect, run_child=child, save=save,
                                   app_context=dict(state_path=str(state_path),
                                                    data_root=workflow_payload["development_machine_data_root"],
                                                    store_id=workflow_payload["development_store_id"],
                                                    machine_id=workflow_payload["machine_id"]) if app_scope else None)
            except Exception as exc:
                pair.update(status="failed", error=str(exc))
                if development_stage and isinstance(exc, (HilCleanupUnverified, inhibited.CleanupUnverified)):
                    development_stage["cleanup_unverified"] = True
            finally:
                atomic_json(session / name, pair)

        def same_image_retest(binding, ordinal=1):
            nonlocal fixture_offered
            started = time.monotonic_ns()
            previous = development_stage
            pressure = bool(request.get("pressure_freshness_id"))
            role = probe_key.replace("_", "-")
            if ordinal > 1:
                role += f"-{ordinal:02d}"
            owner.attendance_phase = role
            result = {"role": role, "status": "failed"}
            try:
                def continuity(required_seconds):
                    if pi_boot_id() != owner.boot:
                        raise ValueError("Pi rebooted before same-image retest")
                    if owner.expires - owner.reserve - owner.clock() < required_seconds:
                        raise ValueError("Insufficient time before the same-image retest recovery reserve")
                    if owner.closing():
                        raise ValueError("Session is closing before same-image retest")
                    verify_session_target(workflow_payload, request)
                    if relevant_processes() or firmware_state.load_state(state_path).sha256 != current_state.sha256:
                        raise ValueError("Same-image retest lost custody or firmware-state continuity")
                    state = current_state.payload
                    if (current_state.role != "development" or state["flash_transaction_id"] != owner.id
                            or [state["source_commit"], state["artifact_sha256"]] != list(binding)
                            or any(sha_file(Path(state[k + "_path"])) != state[k + "_sha256"]
                                   for k in ("artifact", "safe_evidence", "flash_evidence"))):
                        raise ValueError("Same-image retest lacks a verified candidate and evidence")
                    return owner.conn.execute("SELECT request,used,sha FROM dfu_permits WHERE session=? ORDER BY rowid",
                                              (owner.id,)).fetchall()
                bench_control(request, "status")
                before = continuity(860 if envelope else 680 if regulators or app_pressure else 490 if service else 335)
                if before != [(previous["role"], 1, binding[1])] or not previous.get("rom_identity"):
                    raise ValueError("Missing original candidate download")
                prior_raw = json.loads(Path(current_state.payload["safe_evidence_path"]).read_bytes())
                boot = safe_boot_count(prior_raw)
                artifact = Path(current_state.payload["artifact_path"])
                if water96:
                    sys.path.insert(0, str(development / "FreeRTOS-interface"))
                    import service_motion
                    if worktree_state(development) != {"head": binding[0], "branch": None, "status": []}:
                        raise ValueError("Print application checkout changed after candidate SAFE")
                    pilot_live_stamp(prior_raw, pilot_build_stamp(artifact.read_bytes()))
                    # Retain the independent pre-app witness even on an interrupted print.
                    result.update(mcu_boot_count=boot, prior_run_id=prior_raw["run_id"])
                    if printing:
                        result["array_diagnostics"] = request["array_diagnostics"]
                    folder = session / "operator-print"
                    folder.mkdir(exist_ok=False)
                    result["app_log_path"] = str(folder / "app.log")
                    fixture_offered = True
                    fixture = request["action"].removeprefix("attended-") + "-fixture"
                    report["print_fixture"] = service_motion.wait_for_operator(owner.conn, owner.id, prior_raw["run_id"], fixture)
                    continuity(60)
                    check_pickup_rack()
                    try:
                        result.update(print_session.launch(owner, request, workflow_payload, current_state, folder))
                    except print_session.AppCleanupUnverified:
                        previous["cleanup_unverified"] = True
                        raise
                    finally:
                        result["observation"] = print_session.recent_observation(folder)
                        if pickup:
                            try:
                                result["steps"] = print_session.pickup_steps(owner.conn, owner.id)
                            except (ValueError, sqlite3.Error) as read_error:
                                # Preserve a launch failure during evidence loss. An
                                # otherwise clean exit must still fail receipt checks.
                                result["steps"] = []
                                result["observation"]["steps_unavailable"] = type(read_error).__name__
                    if printing:
                        check_array_receipt(result)
                    elif pickup:
                        check_pickup(result["steps"], calibration=calibration)
                        if calibration and not result.get("experiment"):
                            raise ValueError("Missing verified calibration experiment")
                    if continuity(0) != before:
                        raise ValueError("Flash permits changed during the operator app session")
                    result.update(flash_count=0, prior_run_id=prior_raw["run_id"], firmware_state_sha256=current_state.sha256)
                    return result
                if idle or regulators or app_pressure:
                    if worktree_state(development) != {"head": binding[0], "branch": None, "status": []}:
                        raise ValueError("App qualification checkout changed after candidate SAFE")
                    sys.path.insert(0, str(development))
                    from tools.qualification import app_mcu_session, app_mcu_report, production_service
                    analyzer = production_service if service else app_mcu_report
                    module = "production_service" if service else "app_mcu_session"
                    report_key = "service_report" if service else "app_report"
                    folder = session / role
                    folder.mkdir(exist_ok=False)
                    bound = dict(commit=binding[0], image=binding[1], release=owner.release[1],
                                 checkout=str(development), folder=str(folder), state_path=str(state_path),
                                 state_sha256=current_state.sha256, data_root=workflow_payload["development_machine_data_root"],
                                 store_id=workflow_payload["development_store_id"], machine_id=workflow_payload["machine_id"],
                                 machine_uuid=request["machine_uuid"], operator=request["operator"])
                    if service:
                        bound["suite"] = production_service.SUITE
                    if regulators:
                        from tools.qualification import regulator_recovery_report as analyzer
                        pilot_live_stamp(prior_raw, pilot_build_stamp(artifact.read_bytes()))
                        bound.update(suite=analyzer.SUITE, safe_run=prior_raw["run_id"])
                    if app_pressure:
                        from tools.qualification import app_pressure_report as analyzer
                        app_pressure_preview(role, binding[1])
                        pilot_live_stamp(prior_raw, pilot_build_stamp(artifact.read_bytes()))
                        bound.update(suite=analyzer.SUITE, action=role, safe_run=prior_raw["run_id"],
                                     hil=pressure_trial.identity())
                        pressure_trial.require_binding(bound)
                    token = app_mcu_session.issue(owner, bound)
                    env = collector_env()
                    env.update(QT_QPA_PLATFORM="offscreen", XDG_CACHE_HOME=str(folder / "cache"),
                               XDG_CONFIG_HOME=str(folder / "config"), XDG_DATA_HOME=str(folder / "data"))
                    env["LABCRAFT_SERVICE_PERMIT" if service else "LABCRAFT_APP_MCU_PERMIT"] = token
                    try:
                        entry = ("import runpy,sys; sys.path.insert(0,sys.argv.pop(1)); "
                                 "runpy.run_module(sys.argv.pop(1),run_name='__main__')")
                        proc = run(["/usr/bin/setpriv", "--no-new-privs", "--", request["shared_python"],
                                    "-I", "-B", "-c", entry, str(development), f"tools.qualification.{module}", owner.id],
                                   env=env, cwd=folder, owned_group=True, timeout=340 if regulators or app_pressure else 180 if service else 90)
                    except HilCleanupUnverified:
                        previous["cleanup_unverified"] = True
                        raise
                    (folder / "collector.log").write_text(proc.stdout + proc.stderr, encoding="utf-8")
                    path = folder / (role + ".json")
                    observed = json.loads(path.read_bytes())
                    result[report_key] = observed
                    result[report_key + "_sha256"] = sha_file(path)
                    if (proc.returncode or observed["status"] != "passed" or observed["binding"] != bound
                            or observed["session"] != owner.id or observed["suite"] != analyzer.SUITE
                            or observed["host_checks"] != (pressure_trial.confirm(observed["events"]) if app_pressure
                                else analyzer.analyze(observed["cases" if service else "events"]))
                            or not all(row["pass"] for row in observed["host_checks"])):
                        raise ValueError(observed.get("error") or "App qualification suite failed")
                    if regulators:
                        analyzer.verify_gates(owner.conn, owner.id, prior_raw["run_id"], observed["events"])
                    if app_pressure:
                        time.sleep(PERF_DRAIN_S)
                    if continuity(305) != before:
                        raise ValueError("Session continuity changed during idle qualification")
                    # Reuse the normal collector-only SAFE path to witness the MCU
                    # boot/build again before accepting the host evidence.
                    owner.attendance_phase = role + "-witness"
                    witness = run_stage(stage_request, role=role + "-witness", artifact=artifact, session=session,
                                        expected_stamp=pilot_build_stamp(artifact.read_bytes()), collector_only=True)
                    result.update(status=witness["status"], collector_evidence=witness["collector_evidence"],
                                  cleanup_unverified=witness.get("cleanup_unverified", False))
                elif attended:
                    import attended_pressure
                    import pressure_cadence_report
                    import motion_completion_report
                    import service_motion
                    capability = "service_2019" if envelope else "motion_2002" if motion else "attended_2104"
                    evidence_key = "motion" if motion else "pressure"
                    stamp = pilot_build_stamp(artifact.read_bytes())
                    pilot_live_stamp(prior_raw, stamp)
                    if not any(r["test_id"] == 1006 and r["metrics"].get(capability) == 1 for r in prior_raw["results"]):
                        raise ValueError("Candidate SAFE lacks the selected attended capability")
                    folder = session / role
                    folder.mkdir(exist_ok=False)
                    if envelope:
                        fixture_offered = True
                        report["motion_fixture"] = service_motion.wait_for_operator(owner.conn, owner.id, prior_raw["run_id"], "fixture")
                        continuity(660)
                    token = attended_pressure.issue(owner, stamp, boot, prior_raw["run_id"], motion=motion, envelope=envelope,
                                                    performance=not motion and performance_image(binding[1]),
                                                    ordinal=ordinal, qualification=request.get("pressure_trains", 1) > 1,
                                                    reduced_home=request.get("reduced_home", False), staged_home=request.get("staged_home"))
                    env = collector_env()
                    env["LABCRAFT_MOTION_PERMIT" if motion else "LABCRAFT_PRESSURE_PERMIT"] = token
                    try:
                        proc = run(["/usr/bin/setpriv", "--no-new-privs", "--", request["shared_python"],
                                    "-B", str(runner / "tools/attended_pressure.py"), owner.id, str(folder), *(["motion-2019" if envelope else "motion-2002"] if motion else [])],
                                   env=env, cwd=runner, owned_group=True, timeout=630 if envelope else 200)
                    except HilCleanupUnverified:
                        previous["cleanup_unverified"] = True
                        raise
                    (folder / "collector.log").write_text(proc.stdout + proc.stderr, encoding="utf-8")
                    out = folder / (evidence_key + "-report.json")
                    result["collector_evidence"] = collector_evidence(out)
                    if out.exists():
                        result[evidence_key + "_report"] = json.loads(out.read_bytes())
                    checkpoint = out.with_name(out.name + ".reset.json")
                    if checkpoint.exists():
                        result["reset_checkpoint"] = collector_evidence(checkpoint)
                    if proc.returncode or not result["collector_evidence"]["host_handshake_complete"] or checkpoint.exists():
                        raise ValueError("Attended diagnostic stopped; inspect the collector evidence")
                    raw = result[evidence_key + "_report"]
                    analyzer = service_motion if envelope else motion_completion_report if motion else pressure_cadence_report
                    result[evidence_key + "_validation"] = dict(analyzer.analyze(raw),
                        report_sha256=result["collector_evidence"]["sha256"])
                    if not motion:
                        trace_path = folder / pressure_cadence_report.TRACE_FILE
                        result["pressure_trace"] = {"path": str(trace_path), "sha256": sha_file(trace_path)}
                        trace = pressure_cadence_report.decode_export(raw)
                        if sha_bytes(pressure_cadence_report.trace_bytes(trace)) != result["pressure_trace"]["sha256"]:
                            raise ValueError("Pressure evidence changed on the Pi")
                        if trace.get("staged_limit", {}).get("channel") != request.get("staged_home"):
                            raise ValueError("Wrong staged limit channel")
                        if ("automatic_home" in trace) != request.get("reduced_home", False):
                            raise ValueError("Pressure trace differs from the attended home grant")
                        if request.get("pressure_trains", 1) > 1 or request.get("reduced_home"):
                            pressure_cadence_report.verify_train(raw, ordinal)
                    if envelope and (result["motion_validation"]["session"] != owner.id or
                            service_motion.gate_receipt(owner.conn, owner.id, "long-z") != {
                                k: v for k, v in result["motion_validation"]["clearance"].items()
                                if k not in ("prior_ids", "mcu_confirmed")}):
                        raise ValueError("Motion report differs from the owner clearance receipt")
                    if envelope:
                        result["motion_payload_sha256"] = service_motion.report_digest(raw)
                    pilot_live_stamp(raw, stamp)
                    if not motion and performance_image(binding[1]):
                        result["probe_run_id"] = json.loads((folder / "probe.json").read_bytes())["run_id"]
                    result["status"] = "passed"
                else:
                    result = run_stage(stage_request, role=role, artifact=artifact, session=session,
                                       expected_stamp=pilot_build_stamp(artifact.read_bytes()), collector_only=True)
                if result.get("cleanup_unverified"):
                    previous["cleanup_unverified"] = True
                if result["status"] != "passed":
                    raise ValueError("Collector-only SAFE or live build verification failed")
                if performance_image(binding[1]) and (service or attended):
                    time.sleep(PERF_DRAIN_S)
                if idle or regulators or app_pressure:
                    out = session / (role + "-witness") / "safe-report.json"
                else:
                    out = session / role / ("motion-report.json" if motion else "pressure-report.json" if pressure or attended else "safe-report.json")
                if sha_file(out) != result["collector_evidence"]["sha256"]:
                    raise ValueError("Same-image SAFE evidence changed")
                raw = json.loads(out.read_bytes())
                if safe_boot_count(raw) != boot or raw["run_id"] == prior_raw["run_id"] or raw.get("startup_reset_report"):
                    raise ValueError("MCU boot changed or SAFE run ID was reused")
                if idle or regulators or app_pressure:
                    if service and {raw["run_id"], prior_raw["run_id"]}.intersection(
                            row["details"]["run_id"] for row in observed["host_checks"]):
                        raise ValueError("Service selector reused a SAFE witness run ID")
                    result["qualification_raw"] = dict(raw, host_checks=raw.get("host_checks", []) + observed["host_checks"])
                if continuity(0) != before:
                    raise ValueError("DFU permits changed during collector-only retest")
                if probe_key == "attended_2104" and request.get("pressure_trains", 1) > 1:
                    with owner.conn:
                        if owner.conn.execute(
                                "UPDATE pressure_trains SET state=? WHERE session=? AND state='started' AND token=?",
                                (f"verified:{ordinal}", owner.id, hil_digest(token))).rowcount != 1:
                            raise ValueError("Unverified or repeated pressure permit")
                    result["ordinal"] = ordinal
                result.update(flash_count=0, mcu_boot_count=boot, prior_run_id=prior_raw["run_id"],
                              firmware_state_sha256=current_state.sha256)
            except Exception as exc:
                result.update(status="failed", error=str(exc))
                if water96:
                    try:
                        cleanup_unverified = bool(previous.get("cleanup_unverified"))
                        result["diagnostic"] = print_session.failure_report(
                            owner.conn, owner.id, request["action"], result, cleanup_unverified=cleanup_unverified,
                            interrupted=str(exc.__context__) if cleanup_unverified and exc.__context__ else None)
                    except Exception as diagnostic_error:
                        result["diagnostic"] = {"unavailable": type(diagnostic_error).__name__}
                # Allow the on-MCU 1.5 s lease and bounded home cancellation to
                # finish even if the UART or collector vanished before GOODBYE.
                if regulators:
                    # Recovery is a bounded app command, without the 2104
                    # lease. Allow its 30 s home and sensor checks to settle
                    # after a lost UART, collector or operator.
                    time.sleep(33)
                elif attended and not water96:
                    time.sleep(4)
            finally:
                result["elapsed_ms"] = (time.monotonic_ns() - started) / 1e6
                atomic_json(session / (role + ".json"), result)
            return result

        def close():
            nonlocal released_stage
            if pilot and not owner.conn.execute("SELECT 1 FROM requests WHERE session=? AND kind='candidate'",
                                                (owner.id,)).fetchone():
                return
            if pilot or action in {"roundtrip", "restore-released"}:
                if request.get("rack_inspection"):
                    check_pickup_rack()
                released_stage = owner.execute("close", "restore", owner.release, restore, timeout_s=340)
                report["stages"].append(released_stage)

        if pilot:
            commands = iter([0] if single_roundtrip else [0, 1, 0])
        else:
            commands = iter([0] if action in {"roundtrip", "activate-development"} else [])
        def receive(remaining):
            if pilot and len(report["stages"]) == 2 and report["stages"][0].get("status") != "passed":
                return None
            if pilot and development_stage and development_stage.get("status") != "passed":
                # A witnessed collector crash on A may progress to distinct, already-approved B.
                evidence = development_stage.get("collector_evidence", {})
                checkpoint = development_stage.get("reset_checkpoint", {})
                if not (len(report["stages"]) == 1 and development_stage.get("exit_code") == 5
                        and development_stage.get("rom_identity")
                        and (development_stage.get("live_build_stamp") or development_stage.get("build_witness_interrupted"))
                        and checkpoint.get("status") == "captured" and checkpoint.get("profile") == "SAFE"
                        and type(evidence.get("run_id")) is int and checkpoint.get("run_id") == evidence["run_id"]
                        and checkpoint.get("reset_report") == evidence.get("reset_report")
                        and development_stage.get("pi_boot_id") == owner.boot
                        and evidence.get("aborted") is True and evidence.get("reset_report")
                        and not development_stage.get("cleanup_unverified")):
                    return None
            return next(commands, None)
        owner.serve(receive, dispatch_inhibited if monitored_scope(request) else dispatch_candidate, close)

        owner.attendance_phase = "postflight"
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
        last_stage = development_stage if action == "activate-development" else released_stage
        expected_role = "development" if action == "activate-development" else "released"
        expected_image = owner.release if expected_role == "released" else owner.candidates[0]
        final = final_state.payload
        bound = bool(last_stage and last_stage.get("status") == "passed"
                     and final_state.role == expected_role and final["flash_transaction_id"] == owner.id
                     and final["machine_id"] == workflow_payload["machine_id"]
                     and [final["source_commit"], final["artifact_sha256"]] == expected_image
                     and sha_file(Path(final["artifact_path"])) == final["artifact_sha256"]
                     and final["safe_evidence_sha256"] == last_stage["collector_evidence"]["sha256"]
                     and sha_file(Path(final["safe_evidence_path"])) == final["safe_evidence_sha256"]
                     and final["flash_evidence_sha256"] == last_stage["log_sha256"]
                     and sha_file(Path(final["flash_evidence_path"])) == final["flash_evidence_sha256"])
        if scope == "d04" and bound:
            report["final_evidence_verified"] = False
            if water_pilot is None or not unchanged or post_processes:
                raise RuntimeError("Unverified Water postflight")
            water_pilot.postflight(final_state)
            report[probe_key].update(water_pilot.evidence())
            atomic_json(session / "d04.json", report[probe_key])
        report["final_evidence_verified"] = bound
        stage_success = (
            restored and len(report["stages"]) == (2 if single_roundtrip else 4)
            and all(s["status"] == "passed" for s in report["stages"])
            and (not probe_key or report.get(probe_key, {}).get("status") == "passed") if pilot
            else restored and qualified if action == "roundtrip"
            else restored if action == "restore-released"
            else qualified and final_state.role == "development"
        )
        report["status"] = "passed" if stage_success and bound and unchanged and not post_processes else "failed"
        if scope != "d04" and ("c01" in request or "c02" in request or app_scope) and bound:
            report[monitored_scope(request) + "_close"] = dict(state=base64.b64encode(state_path.read_bytes()).decode(),
                                        safe=base64.b64encode(Path(final["safe_evidence_path"]).read_bytes()).decode())
            if report["status"] == "passed":
                from tools.qualification.hil.inhibited_evidence import verify_single_close
                verify_single_close(report, final_state.sha256, c02="c02" in request, app_scope=app_scope)
        if pilot and not stage_success:
            report["failure"] = ("The legacy roundtrip or same-image SAFE retest did not pass." if comparison_leg
                                 else "The complete A/B/A and release SAFE sequence did not pass.")
        if idle and not stage_success:
            report["failure"] = "Candidate SAFE, idle qualification suite or release restoration failed."
        if request.get("pressure_freshness_id") and not stage_success:
            report["failure"] = "Candidate SAFE, pressure diagnostic or released SAFE did not pass."
        if attended and not stage_success:
            report["failure"] = "Candidate SAFE, attended diagnostic or release restoration failed."
        if scope == "d04" and report.get(probe_key, {}).get("status") == "review" and bound and restored:
            report["failure"] = "Water item requires review. Preserve the sealed receipt and timing flags."
        if action in {"roundtrip", "restore-released"} and not restored:
            report["failure"] = "Released firmware could not be restored and SAFE-verified."
        elif action in {"roundtrip", "activate-development"} and not qualified:
            report["failure"] = "Development firmware did not pass SAFE; released firmware was restored."
        elif (monitored_scope(request) and not report["stages"]
              and not report.get("firmware_state_transitions")
              and not owner.conn.execute("SELECT 1 FROM requests WHERE session=?", (owner.id,)).fetchone()):
            # No download was requested, so this transaction cannot have a
            # fresh SAFE receipt. Keep the run failed and check the baseline.
            detail = report.get(probe_key, {}).get("error", "No candidate request")
            profile = app_scope.upper() if app_scope else "C02" if "c02" in request else "C01" if "c01" in request else "Inhibited pair"
            report["failure"] = f"{profile} stopped before installation ({detail})."
            if (unchanged and not post_processes and final_state.role == "released"
                    and report["firmware_state_before"] == report["firmware_state_after"]
                    and final_state.sha256 == request[monitored_scope(request)]["released_state"]
                    and all(sha_file(Path(final[k + "_path"])) == final[k + "_sha256"]
                            for k in ("artifact", "safe_evidence", "flash_evidence"))):
                report["unchanged_release_sha256"] = final_state.sha256
            else:
                report["failure"] += " Could not verify unchanged released state and protected resources."
        elif not bound or not unchanged or post_processes:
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
    if getattr(owner, "rack_inspection", None):
        report["rack_inspection"] = owner.rack_inspection
    if getattr(owner, "attendance", None) is not None:
        report["attendance"] = dict(owner.attendance, gaps=list(owner.attendance["gaps"]))
    if water96 and report.get(probe_key, {}).get("app_log_path"):
        # Preserve the original verdict, including failures and custody holds.
        report["performance"] = print_session.performance_report(
            session / "operator-print", session_id, roundtrip=report)
    atomic_json(report_path, report)
    report["report_path"] = str(report_path)
    report["report_sha256"] = sha_file(report_path)
    return report


def session_grant(request, *, replay_array=False):
    if request["action"] == "attended-array":
        if request.get("array_diagnostics") not in ("passive", "checkpoints") and not (
                replay_array and "array_diagnostics" not in request
                and request.get("development_artifact_sha256") == LEGACY_PRINT_IMAGE):
            raise ValueError("Missing or unknown array diagnostic mode")
    elif "array_diagnostics" in request:
        raise ValueError("Array diagnostics require an attended array")
    check_production_binding(request, request.get("development_artifact_sha256"),
                             request.get("released_tag_commit"), request.get("released_artifact_sha256"))
    if "rack_inspection" in request:
        if (not request["rack_inspection"] or request["action"] != "restore-released"
                or request.get("motion_recovery") is not True or request.get("attended_confirmation") != ARRAY_RECOVERY
                or not request.get("operator", "").strip() or request.get("port") != LC001_UART):
            raise ValueError("Rack inspection requires a release-only array recovery grant")
        check_print_binding(request, request["development_artifact_sha256"], request["released_tag_commit"],
                            request["released_artifact_sha256"])
    for scope in APP_SCOPES:
        if (request.get("action") == "attended-" + scope) != (scope in request):
            raise ValueError("App qualification requires its own plan and powered grant")
    if (request.get("action") == "attended-c02") != ("c02" in request):
        raise ValueError("C02 requires its own plan, predecessor and powered grant")
    if reserved_pair_image(request.get("released_artifact_sha256")):
        raise ValueError("A reserved bench image cannot be a recovery release")
    if monitored_scope(request):
        check_inhibited_request(request)
    elif request["action"] != "restore-released":
        digests = [request.get("development_artifact_sha256"),
                   *(row["sha256"] for row in request.get("pilot_candidates", []))]
        for digest in digests:
            if reserved_pair_image(digest):
                raise ValueError(reserved_message(digest))
    comparison = request.get("comparison_id")
    leg = request.get("comparison_leg")
    timed = request.get("timed_pilot_id")
    pressure = request.get("pressure_freshness_id")
    envelope = request["action"] == "attended-2019"
    motion = envelope or request["action"] == "attended-2002"
    attended = request["action"] in ATTENDED_FIXTURES
    if request["action"] in APP_PRESSURE:
        app_pressure_preview(request["action"], request.get("development_artifact_sha256"))
    if request["action"] == "attended-regulators" and request.get("development_artifact_sha256") != M45_RECOVERY_IMAGE:
        raise ValueError("Regulator recovery requires the exact reviewed Pressure image")
    if request["action"] in WATER96_ACTIONS:
        check_print_binding(request, request.get("development_artifact_sha256"),
                            request.get("released_tag_commit"), request.get("released_artifact_sha256"),
                            replay_array=replay_array)
    service = request.get("production_service_id")
    if service is not None and (request.get("app_mcu_id") is not None or
            not service_image_allowed(request.get("development_artifact_sha256"), inhibited_pair="inhibited_pair" in request,
                                      c01="c01" in request)):
        raise ValueError("Production service requires its exclusive grant and measured image")
    idle_id = idle_session_id(request)
    if idle_id is not None and (
        request["action"] != "safe-pilot" or request.get("bench_mode") is not True
        or not isinstance(idle_id, str) or str(UUID(idle_id)) != idle_id or idle_id != request["windows_transaction_id"]
        or request.get("attended_confirmation") != (C01_CONFIRMATION if "c01" in request else
                                                   INHIBITED_CONFIRMATION if "inhibited_pair" in request else
                                                   PRODUCTION_SERVICE_CONFIRMATION if service else APP_MCU_CONFIRMATION) or request.get("port") != LC001_UART
        or any(v is not None for v in (pressure, comparison, leg, timed, request.get("attended_2104_id"), request.get("attended_2002_id"), request.get("recovery_of")))
    ):
        raise ValueError("Invalid LC-001 idle qualification suite grant")
    key = fixture_grant(request["action"], request)
    if key:
        if (not attended or request.get("bench_mode") is not True or not isinstance(key, str)
                or str(UUID(key)) != key or key != request["windows_transaction_id"]
                or request.get("port") != LC001_UART
                or any(value is not None for value in (pressure, comparison, leg, timed, request.get("recovery_of")))):
            raise ValueError("Invalid attended fixture session grant")
    if pressure is not None and (
        request["action"] != "safe-pilot" or request.get("bench_mode") is not True or not isinstance(pressure, str)
        or str(UUID(pressure)) != pressure or pressure != request["windows_transaction_id"]
        or comparison is not None or leg is not None or timed is not None or request.get("recovery_of") is not None
    ):
        raise ValueError("Invalid LC-001 pressure diagnostic grant")
    if timed is not None and (
        request["action"] != "safe-pilot" or request.get("bench_mode") is not True
        or not isinstance(timed, str) or str(UUID(timed)) != timed or timed != request["windows_transaction_id"]
        or comparison is not None or leg is not None or request.get("recovery_of") is not None
    ):
        raise ValueError("Invalid timed LC-001 SAFE grant")
    if comparison is not None or leg is not None:
        if (request["action"] != "safe-pilot" or request.get("bench_mode") is not True
                or not isinstance(comparison, str) or comparison_session(comparison, leg) != request["windows_transaction_id"]):
            raise ValueError("Invalid LC-001 legacy comparison grant")
    if attended or request["action"] == "safe-pilot":
        if request.get("bench_mode"):
            if (request.get("pilot_target_policy") != LC001_WIRED_POLICY or request.get("machine_uuid") != LC001_MACHINE_UUID
                    or request.get("released_tag") != "v1.3.1"):
                raise ValueError("LC-001 bench pilot requires the wired-target grant and v1.3.1")
        elif request.get("pilot_target_policy") is not None:
            raise ValueError("LC-001 wired identification requires bench custody")
        rows = request["pilot_candidates"]
        expected = 1 if pressure or attended or idle_id else 2
        if (pressure or attended or idle_id) and (len(rows) != 1 or rows[0]["commit"] != request["expected_commit"]
                         or rows[0]["sha256"] != request["development_artifact_sha256"]):
            raise ValueError("The grant requires the single bound development artifact")
        if (len(rows) != expected or not request["operator"].strip()
                or any(not re.fullmatch(r"[a-f0-9]{40}", row["commit"])
                       or not re.fullmatch(r"[a-f0-9]{64}", row["sha256"]) for row in rows)
                or len({row["sha256"] for row in rows}) != expected):
            raise ValueError("Invalid two-image SAFE grant")
        if comparison:
            row = rows[1 if leg == 2 else 0]
            return {"request": request, "comparison_id": comparison, "candidates": [[row["commit"], row["sha256"]]],
                    "max_attempts": 1, "restore_on_close": True}
        return candidate_grant(request, 1 if pressure or attended or idle_id else 3)
    return {"request": request, "candidates": [[request["expected_commit"], request["development_artifact_sha256"]]],
            "max_attempts": 1, "restore_on_close": request["action"] != "activate-development"}


def check_optimized_reference(root, request):
    baseline = hil_lookup(root, LC001_OPTIMIZED_SESSION)
    receipt = baseline.get("report") or {}
    if (baseline["state"] != "closed" or receipt.get("report_sha256") != LC001_OPTIMIZED_REPORT_SHA
            or not receipt.get("bench_exit", {}).get("result", {}).get("restored")):
        raise ValueError("Missing the closed optimized LC-001 pilot")
    path = Path(receipt["report_path"])
    data = path.read_bytes()
    if sha_bytes(data) != LC001_OPTIMIZED_REPORT_SHA:
        raise ValueError("Optimized pilot evidence changed")
    report = json.loads(data)
    candidates = request["pilot_candidates"]
    expected = [(item["commit"], item["sha256"], item["build_stamp"]) for item in (candidates[0], candidates[1], candidates[0])]
    observed = [(s["source_commit"], s["artifact_sha256"], s["live_build_stamp"]) for s in report["stages"][:-1]]
    release = report["preflight"]
    if (report["transaction_id"] != LC001_OPTIMIZED_SESSION or report["status"] != "passed" or observed != expected
            or release["released_tag_commit"] != request["released_tag_commit"]
            or release["released_artifact_sha256"] != request["released_artifact_sha256"]
            or release["workflow_config_canonical_sha256"] != request["workflow_config_canonical_sha256"]
            or release["production_worktree"] != {"branch": request["expected_production_branch"],
                    "head": request["expected_production_head"], "status": []}):
        raise ValueError("Comparison images, protected checkout or fixture differ from the optimized pilot")


def watch_attendance(root, key, fd, phase=lambda: "session", evidence=None, *, inhibited=False):
    if evidence is None:
        evidence = {}
    evidence.update(status="waiting", heartbeat_bytes=0, max_gap_s=0.0, gaps=[])
    started = last = time.monotonic()

    def receive():
        nonlocal last
        data = b""
        reason = None
        read_started = None
        deadline = last + 3.0
        try:
            remaining = deadline - time.monotonic()
            ready = remaining > 0 and select.select([fd], [], [], remaining)[0]
            if ready:
                read_started = time.monotonic()
                data = os.read(fd, 4096)
        except OSError as exc:
            reason = "read_error"
            evidence["errno"] = exc.errno
        else:
            if not ready:
                reason = "timeout"
            elif not data:
                reason = "eof"
            elif data.strip(b"."):
                reason = "invalid_data"
        received = time.monotonic()
        # A late wake-up can return readable with several old bytes queued.
        # Only a valid read completed before the absolute deadline renews it.
        if reason is None and received >= deadline:
            reason = "timeout"
        gap = record_heartbeat_gap(evidence, started, last, received, phase=phase(),
                                   bytes_read=len(data), outcome=reason or "heartbeat",
                                   read_started_monotonic_s=read_started)
        if reason is None:
            evidence.update(status="live", heartbeat_bytes=evidence["heartbeat_bytes"] + len(data),
                            max_gap_s=max(evidence["max_gap_s"], gap))
            if inhibited:
                # The worker and owner both check this timestamp, including between slots.
                now_boot = hil_clock()
                with closing(sqlite3.connect(root / "sessions.sqlite", timeout=1)) as db, db:
                    if db.execute("""UPDATE inhibited_contact_v1 SET contact=? WHERE session=?
                            AND (contact IS NULL OR (contact<=? AND contact>?))""",
                            (now_boot, key, now_boot, now_boot - 3)).rowcount != 1:
                        evidence.update(status="lost", reason="expired Pi heartbeat")
                        return False
            last = received
            return True
        evidence.update(status="lost", reason=reason, observed_at_utc=now(),
                        seconds_since_heartbeat=gap)
        return False

    if fd is None:
        raise RuntimeError("Attended session lacks a Windows heartbeat stream")
    if not receive():
        raise RuntimeError("Attended session lacks a live Windows controller: " + evidence["reason"])
    def monitor():
        try:
            while receive():
                pass
        finally:
            hil_request_close(root, key)
    threading.Thread(target=monitor, daemon=True).start()
    return evidence


def firmware_session(request, attendance_fd=None):
    root = hil_control_root()
    key = str(UUID(request["windows_transaction_id"]))
    if request["action"] == "session-close":
        return hil_request_close(root, key)
    if request["action"] == "session-status":
        return hil_lookup(root, key)
    if request["action"] not in {"roundtrip", "safe-pilot", *ATTENDED_FIXTURES, "activate-development", "restore-released"}:
        raise ValueError("unknown firmware action")
    if request.get("motion_recovery") and not (
            request["action"] == "restore-released" and request.get("recovery_of") and request.get("bench_mode") is True
            and request.get("attended_confirmation") in (RECOVER_2019, PRINT_RECOVERY, PICKUP_RECOVERY, CALIBRATION_RECOVERY, ARRAY_RECOVERY)
            and request.get("pilot_target_policy") == LC001_WIRED_POLICY
            and request.get("released_tag") == "v1.3.1" and request.get("machine_uuid") == LC001_MACHINE_UUID):
        raise ValueError("Invalid powered-session recovery grant")
    grant = session_grant(request)
    old = hil_lookup(root, key)
    if old["state"] != "unknown":
        if request.get("timed_pilot_id") or request.get("pressure_freshness_id") or request["action"] in ATTENDED_FIXTURES or idle_session_id(request):
            raise RuntimeError("Pilot already claimed; inspect the original session receipt")
        if old["request_digest"] != hil_digest(grant):
            raise RuntimeError("session ID already bound to different request")
        if old["report"] is not None:
            return old["report"]
        raise RuntimeError("session already claimed; use session status to reconcile")
    recovery = {k: request[k] for k in ("production_repo", "port", "firmware_state_path", "released_tag", "machine_uuid",
                                        "workflow_config_canonical_sha256")}
    recovery["release"] = [request["released_tag_commit"], request["released_artifact_sha256"]]
    pilot = request["action"] in {"safe-pilot", *ATTENDED_FIXTURES}
    previous_state = None
    duration = pilot_seconds_left(request["pilot_expires_utc"]) if pilot or request.get("recovery_of") else 900
    if request.get("comparison_id"):
        check_optimized_reference(root, request)
    if request.get("comparison_leg", 1) > 1:
        leg = request["comparison_leg"] - 1
        prior_id = comparison_session(request["comparison_id"], leg)
        prior = hil_lookup(root, prior_id)
        expected = session_grant(dict(request, windows_transaction_id=prior_id, comparison_leg=leg))
        previous_report = prior.get("report") or {}
        if (prior["state"] != "closed" or prior["request_digest"] != hil_digest(expected)
                or prior["boot_id"] != pi_boot_id() or prior["close_requested"]
                or previous_report.get("status") != "passed" or not previous_report.get("final_evidence_verified")
                or not previous_report.get("bench_exit", {}).get("result", {}).get("restored")):
            raise RuntimeError("Previous comparison roundtrip is unverified, revoked or belongs to a different grant")
        previous_state = previous_report["firmware_state_after"]["sha256"]
        duration = min(duration, prior["expires_at_boottime_s"] - hil_clock())
    with PiHilSession.open(root, key, grant, boot=pi_boot_id(), clock=hil_clock,
                           duration=duration, reserve=PILOT_RECOVERY_RESERVE_S if pilot else 400,
                           recovery_binding=recovery, recovery_only=request["action"] == "restore-released",
                           rack_inspection=request.get("rack_inspection")) as owner:
        owner.previous_comparison_state = previous_state
        if owner.previous_sessions:
            has_gates = owner.conn.execute("SELECT 1 FROM sqlite_master WHERE name='motion_2019_gates'").fetchone()
            powered = [sid for sid in owner.previous_sessions if has_gates and owner.conn.execute(
                "SELECT 1 FROM motion_2019_gates WHERE session=? AND stage IN ('fixture','print-fixture','pickup-fixture','calibration-fixture','array-fixture')", (sid,)).fetchone()]
            if (powered or request.get("motion_recovery")) and not (
                    request.get("motion_recovery") and powered == owner.previous_sessions == [request.get("recovery_of")]):
                owner.finish({"status": "failed", "error": "Original powered session requires attended recovery"}, verified=True)
                raise ValueError("Original powered session requires attended recovery")
        if requires_windows_heartbeat(request):
            owner.attendance = {}
            try:
                if request.get("staged_home"):
                    verify_staged_passive_session(owner.conn, key, request["pilot_candidates"][0], request["staged_home"], pi_boot_id())
                owner.attendance_phase = "bench-entry"
                options = {}
                if monitored_scope(request):
                    with owner.conn:
                        owner.conn.execute("CREATE TABLE IF NOT EXISTS inhibited_contact_v1(session TEXT PRIMARY KEY, contact REAL)")
                        owner.conn.execute("INSERT INTO inhibited_contact_v1 VALUES(?,NULL)", (key,))
                    options["inhibited"] = True
                owner.attendance = watch_attendance(root, key, attendance_fd, lambda: owner.attendance_phase,
                                                    owner.attendance, **options)
            except Exception as exc:
                owner.finish({"status": "failed", "error": str(exc), "attendance": owner.attendance}, verified=True)
                raise
        bench = request.get("bench_mode") is True
        old_session = request.get("recovery_of")
        if bench or old_session:
            try:
                if not bench or request["machine_uuid"] != LC001_MACHINE_UUID:
                    raise ValueError("Bench custody requires LC-001")
                if old_session:
                    if (request["action"] != "restore-released" or owner.previous_sessions != [old_session]
                            or request["released_tag"] != "v1.3.1"):
                        raise RuntimeError("Recovery grant or unsettled printer session differs")
                    rows = owner.conn.execute("SELECT request,used,serial,usb_path FROM dfu_permits WHERE session=?",
                                              (old_session,)).fetchall()
                    parent = hil_lookup(root, old_session)
                    if request.get("motion_recovery"):
                        original = parent.get("report") or {}
                        stages = original.get("stages", [])
                        expected_action = {PRINT_RECOVERY: "attended-print", PICKUP_RECOVERY: "attended-pickup",
                                           CALIBRATION_RECOVERY: "attended-calibration",
                                           ARRAY_RECOVERY: "attended-array",
                                           RECOVER_2019: "attended-2019"}[request["attended_confirmation"]]
                        if request.get("rack_inspection"):
                            check_interrupted_parent(request, parent)
                            owner.interrupted_array = original
                        elif (len(stages) != 2 or stages[-1].get("role") != "released-restore"
                              or stages[-1].get("status") != "failed"):
                            raise RuntimeError("Original powered-session restore attempt is missing or uncertain")
                        if (original.get("action") != expected_action or parent["state"] != "recovery-required"
                                or stages[0].get("status") != "passed" or stages[0].get("cleanup_unverified")
                                or stages[0].get("artifact_sha256") != request["development_artifact_sha256"]
                                or rows != [("candidate-1", 1, stages[0]["rom_identity"]["serial"], stages[0]["rom_identity"]["usb_path"])]
                                or stages[0]["rom_identity"].get("policy") != LC001_WIRED_POLICY):
                            raise RuntimeError("Original powered-session download or recovery outcome is uncertain")
                    elif rows != [("candidate-1", 1, None, None)]:
                        raise RuntimeError("A prior download was admitted or its outcome is uncertain")
                    if parent["report"]["lease"]["pi_boot_id"] != owner.boot:
                        raise RuntimeError("Pi rebooted since the physically identified pre-download stop")
                    entry = bench_control(request, "status")
                elif pilot:
                    entry = bench_control(request, "enter")
                else:
                    raise ValueError("Bench custody requires an explicit pilot or attended recovery")
            except Exception as exc:
                owner.finish({"status": "failed", "error": str(exc)}, verified=True)  # no hardware dispatch
                raise
        report = execute_firmware(request, owner)
        if bench:
            report["bench_entry"] = entry
        stages = report["stages"]
        post = report.get("postflight", {})
        pre = report.get("preflight", {})
        verified = (post.get("processes") == [] and post.get("production_worktree") == pre.get("production_worktree")
                    and post.get("development_worktree") == pre.get("development_worktree")
                    and report.get("final_evidence_verified") is True and stages and stages[-1].get("status") == "passed"
                    and report.get("final_firmware_role") == (
                        "development" if request["action"] == "activate-development" else "released"))
        touched = owner.conn.execute("SELECT 1 FROM requests WHERE session=?", (key,)).fetchone()
        if old_session and verified:
            # Close the recovery journal and reconcile the old reservation before its OS gate opens.
            owner.finish(report, verified=True)
        if bench and (verified or (not old_session and not touched)):
            try:
                report["bench_exit"] = bench_control(request, "leave")
            except Exception as exc:
                report.update(status="failed", bench_exit_error=str(exc), bench_exit_owner_pid=os.getpid())
                owner.finish(report, verified=False)
                return report
        owner.finish(report, verified=bool(verified or not touched))
        return report


def verify_timed_journal(receipt):
    requests = [(item["id"], item["stage"], item["state"]) for item in receipt["requests"]]
    expected = [(f"candidate-{i}", "candidate", "complete") for i in (1, 2, 3)]
    if receipt["state"] != "closed" or requests != [*expected, ("close", "restore", "complete")]:
        raise RuntimeError("Timed pilot requires four completed requests and a closed Pi journal")


def wait_for_attended_owner(pid, fd):
    # The SSH parent can see whether the same input is readable while the
    # detached owner is busy. Only the owner may consume bytes or grant work.
    samples = deque(maxlen=30000)  # Covers a 45-minute grant at 10 Hz.
    error = None
    while True:
        finished, status = os.waitpid(pid, os.WNOHANG)
        if finished:
            break
        try:
            started = time.monotonic()
            ready = bool(select.select([fd], [], [], 0)[0])
            samples.append((started, time.monotonic(), ready))
        except (ValueError, OSError) as exc:
            error = type(exc).__name__
            _, status = os.waitpid(pid, 0)
            break
        time.sleep(0.1)
    return os.waitstatus_to_exitcode(status), samples, error


def describe_input_during_gaps(samples, gaps, error):
    samples = list(samples)
    starts = [s[0] for s in samples]
    windows = []
    for gap in gaps:
        end = gap["observed_monotonic_s"]
        start = end - gap["gap_s"]
        read_started = gap["read_started_monotonic_s"]
        until = end if read_started is None else read_started
        # Exclude polls straddling a read. An empty pipe after consumption
        # says nothing about when data first became available.
        window = [s for s in samples[bisect_left(starts, start):bisect_right(starts, until)] if s[1] <= until]
        first_ready = next((s[1] for s in window if s[2]), None)
        last_empty = next((s[0] for s in reversed(window) if not s[2]), None)
        boundaries = [start, *(s[0] for s in window), until]
        windows.append(dict(observed_monotonic_s=end, samples=len(window),
                            max_poll_interval_s=max(right - left for left, right in zip(boundaries, boundaries[1:])),
                            last_empty_after_previous_read_s=None if last_empty is None else last_empty - start,
                            readable_before_read_s=None if first_ready is None else until - first_ready))
    return dict(source="SSH parent, non-consuming stdin readiness", interval_s=0.1,
                retained_samples=len(samples), error=error, gaps=windows)


def detached_firmware_session(request):
    # A lost SSH pipe must not take custody or released restoration down with it.
    # The attended child uses SSH stdin for heartbeat reads and returns through the journal.
    attended = requires_windows_heartbeat(request)
    with tempfile.TemporaryFile() as errors:
        if attended:
            pid = os.fork()
            if pid == 0:
                os.setsid()
                os.dup2(errors.fileno(), 1)
                os.dup2(errors.fileno(), 2)
                try:
                    firmware_session(request, attendance_fd=0)
                except BaseException:
                    import traceback
                    traceback.print_exc()
                    os._exit(1)
                os._exit(0)
            status, samples, observer_error = wait_for_attended_owner(pid, 0)
        else:
            child = start_hil_owner(SESSION_WORKER_SOURCE, sys.argv[1], errors)
            status = child.wait()
        errors.seek(0)
        detail = errors.read(4096).decode("utf-8", errors="replace")
    receipt = hil_lookup(hil_control_root(), request["windows_transaction_id"])
    if status or receipt.get("report") is None:
        raise RuntimeError("Reconcile original Pi session (" + receipt["state"] + "): " + detail)
    if request.get("timed_pilot_id") and receipt["report"].get("status") == "passed":
        verify_timed_journal(receipt)
    if attended:
        gaps = receipt["report"].get("attendance", {}).get("gaps", [])
        return dict(receipt["report"], ssh_input_observation=describe_input_during_gaps(samples, gaps, observer_error))
    return receipt["report"]


def main():
    request = json.loads(base64.urlsafe_b64decode(sys.argv[1]).decode("utf-8"))
    if sys.argv[2:] == ["owner"]:
        firmware_session(request)
        return
    if request["action"] == "pilot-lock-status":
        if request.get("bench_mode"):
            with hil_machine_lock(hil_control_root()):
                hil_require_idle(hil_control_root())
                result = {"entry": bench_control(request, "enter")}
                try:
                    result["contention"] = bench_control(request, "status")
                    for path in (HIL_PRODUCTION_CHECKOUT, Path("/home/labcraft/LabCraft_printer-dev")):
                        git = worktree_state(path)
                        if git["status"]:
                            raise RuntimeError("Bench view changed Git state")
                        result[str(path)] = git
                    if "inhibited_observer_commit" in request:
                        commit = request["inhibited_observer_commit"]
                        try:
                            result["inhibited_observer"] = inhibited_observer_preflight(commit, result[PRINT_CHECKOUT])
                            water = result["inhibited_observer"].get("water_stage")
                            if water:
                                if water["helper"] != request["bench_sha256"]:
                                    raise ValueError("Unreviewed Water bench helper")
                                result["water_prior"] = water_prior_inventory(result["entry"]["result"]["boot_id"])
                                result["water_uart"] = bench_control(request, "uart-idle")
                                check_water_uart(result["water_uart"]["result"], request["windows_transaction_id"],
                                                 result["entry"]["result"]["boot_id"])
                        except (OSError, ValueError, RuntimeError, KeyError, TypeError, sqlite3.Error,
                                subprocess.SubprocessError) as exc:
                            # Preserve the refusal alongside the independent exit receipt.
                            result["inhibited_observer"] = dict(commit=commit, error=str(exc))
                finally:
                    result["exit"] = bench_control(request, "leave")
        else:
            result = {"production_head": git_text(HIL_PRODUCTION_CHECKOUT, "rev-parse", "HEAD"),
                      "files": pilot_guard_hashes(HIL_PRODUCTION_CHECKOUT)}
    elif request["action"] in {"session-status", "session-close"}:
        result = firmware_session(request)
    else:
        result = detached_firmware_session(request)
    print(json.dumps(result, sort_keys=True, separators=(",", ":")))


if __name__ == "__main__":
    main()
'''


def attended_worker_bootstrap(packet_size: int) -> str:
    # read1() never takes more than the requested bytes from the OS pipe.
    # After fork the attendance monitor reads that same pipe with os.read().
    return f"""import base64, sys
remaining = {packet_size}
packet = bytearray()
while remaining:
    block = sys.stdin.buffer.read1(min(remaining, 65536))
    if not block:
        raise EOFError("Incomplete firmware worker source")
    packet.extend(block)
    remaining -= len(block)
exec(base64.b64decode(packet, validate=True))
"""


def run_remote_roundtrip(
    *,
    pi_host: str,
    pi_user: str,
    identity_file: Path | None,
    request: Mapping[str, Any],
    timeout_seconds: int = 720,
    attendance_trace: dict[str, Any] | None = None,
) -> dict[str, Any]:
    if "d04" in request or request.get("action") == "attended-d04":
        pilot_contract.check_inhibited_request(request)
        if not pilot_contract.requires_windows_heartbeat(request):
            raise FirmwareWorkflowError("Water requires continuous attendance")
    target = pi_host if "@" in pi_host else f"{pi_user}@{pi_host}"
    encoded = base64.urlsafe_b64encode(
        json.dumps(dict(request), sort_keys=True).encode("utf-8")
    ).decode("ascii")
    observer = request.get("action") in ("attended-2019", *pilot_contract.WATER96_ACTIONS, "session-status")
    command = [
        "ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=15",
        "-o", f"ServerAliveInterval={5 if observer else 15}", "-o", f"ServerAliveCountMax={2 if observer else 8}",
    ]
    if identity_file is not None:
        command.extend(["-i", str(identity_file)])
    command.append(target)
    if request.get("bench_mode"):
        command.extend(["sudo", "-n", "/usr/bin/setpriv", "--reuid=labcraft", "--regid=labcraft-hil", "--init-groups", "--"])
    source = ("SESSION_WORKER_SOURCE = " + repr(REMOTE_FIRMWARE_ROUNDTRIP)
              + "\nexec(compile(SESSION_WORKER_SOURCE, '<firmware-owner>', 'exec'))\n")
    attended = pilot_contract.requires_windows_heartbeat(request)
    if attended:
        source_packet = base64.b64encode(source.encode())
        bootstrap = attended_worker_bootstrap(len(source_packet))
        if "d04" in request:
            command.extend([pilot_contract.PRINT_PYTHON, "-I", "-B"])
        else:
            command.append("python3")
        command.extend(["-u", "-c", "'" + bootstrap + "'", encoded])
    elif request.get("action") == "session-status":
        source = SESSION_SUPPORT + "\nroot = hil_control_root()\nreceipt = hil_lookup(root, sys.argv[1])\n"
        # Only an explicit StatusOf on the original print receipt requests live diagnostics.
        grant = request.get("print_grant_sha256")
        if isinstance(grant, str) and re.fullmatch(r"[0-9a-f]{64}", grant):
            source += Path(__file__).with_name("operator_print_status.py").read_text(encoding="utf-8")
            source += f"""
if receipt.get("state") == "open" and receipt.get("request_digest") == "{grant}":
    folder = root.parent / "firmware-sessions" / receipt["session_id"] / "operator-print"
    receipt["observation"] = recent_observation(folder)
"""
        source += "print(json.dumps(receipt))\n"
        command.extend(["python3", "-", str(UUID(request["windows_transaction_id"]))])
    else:
        command.extend(["python3", "-", encoded])
    try:
        if attended:
            # Keep the same SSH stream alive. A killed client, EOF or silent
            # connection revokes dispensing while the detached Pi owner recovers.
            with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as child:
                writer = child.stdin
                child.stdin = None
                stopped = threading.Event()
                trace = {} if attendance_trace is None else attendance_trace
                def send_attendance():
                    try:
                        with writer:
                            writer.write(source_packet)
                            writer.flush()
                            started = last_flush = time.monotonic()
                            trace.update(heartbeat_bytes=0, max_gap_s=0.0, gaps=[])
                            while not stopped.wait(0.5):
                                writer.write(b".")
                                writer.flush()
                                flushed = time.monotonic()
                                gap = pilot_contract.record_heartbeat_gap(trace, started, last_flush, flushed)
                                trace.update(heartbeat_bytes=trace["heartbeat_bytes"] + 1,
                                             max_gap_s=max(trace["max_gap_s"], gap))
                                last_flush = flushed
                    except (OSError, ValueError) as exc:
                        trace["write_error"] = type(exc).__name__
                sender = threading.Thread(target=send_attendance, daemon=True)
                sender.start()
                try:
                    stdout, stderr = child.communicate(timeout=timeout_seconds)
                finally:
                    stopped.set()
                    if child.poll() is None:
                        child.kill()
                        child.wait()
                    sender.join(timeout=2)
                completed = subprocess.CompletedProcess(command, child.returncode, stdout.decode(), stderr.decode(errors="replace"))
        else:
            completed = subprocess.run(command, input=source, capture_output=True, text=True, check=False, timeout=timeout_seconds)
    except subprocess.TimeoutExpired as exc:
        raise FirmwareTransportError(
            "Remote firmware round-trip timed out; released state must be inspected."
        ) from exc
    if completed.returncode == 255:
        raise FirmwareTransportError("SSH connection lost: " + completed.stderr.strip())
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


def motion_receipt(receipt, session_id, grant_sha, action="attended-2019"):
    if receipt.get("session_id") != session_id:
        raise FirmwareWorkflowError("Pi session receipt identity differs.")
    state = receipt.get("state")
    if state == "unknown":
        return None
    if receipt.get("request_digest") != grant_sha:
        raise FirmwareWorkflowError("Pi journal belongs to a different motion grant.")
    if state in ("open", "closing") and receipt.get("report") is None:
        return None
    result = receipt.get("report")
    if state not in ("closed", "reconciled", "recovery-required") or not isinstance(result, dict):
        raise FirmwareWorkflowError(f"No sealed motion result in Pi journal ({state}).")
    if (result.get("action") != action or result.get("transaction_id") != session_id
            or result.get("windows_transaction_id") != session_id):
        raise FirmwareWorkflowError(f"Pi journal has no matching motion report: {result.get('error', state)}")
    if result.get("status") == "passed" and (state != "closed" or not result.get("final_evidence_verified")
            or not result.get("bench_exit", {}).get("result", {}).get("restored")):
        raise FirmwareWorkflowError("Passing motion journal lacks verified release or bench exit.")
    return result


def reconnect_motion_observer(session_id, grant_sha, deadline, connection, action="attended-2019"):
    # Reconnects have no candidate, hardware permit or dispatch action.
    lookup = {"action": "session-status", "windows_transaction_id": session_id}
    unknown = 0
    while (left := deadline - time.monotonic()) > 0:
        try:
            receipt = run_remote_roundtrip(**connection, request=lookup, timeout_seconds=min(20, left))
        except FirmwareTransportError:
            pass
        else:
            result = motion_receipt(receipt, session_id, grant_sha, action)
            if result is not None:
                return result
            unknown = unknown + 1 if receipt["state"] == "unknown" else 0
            if unknown >= 3:
                raise FirmwareTransportError("Pi has no record of this grant. Inspect -StatusOf before any new session.")
        time.sleep(min(5, max(0, deadline - time.monotonic())))
    raise FirmwareTransportError("No sealed Pi result retrieved. Use -StatusOf on the original Windows receipt.")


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
    if (stage.get("role") not in ("development", "candidate-2") or stage.get("status") != "passed"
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
        choices=("roundtrip", "safe-pilot", *pilot_contract.ATTENDED_FIXTURES, "pilot-lock-status", "restore-released", "activate-development"),
        default="roundtrip",
    )
    parser.add_argument("--pi-host", required=True)
    parser.add_argument("--pi-user", default="labcraft")
    parser.add_argument("--ssh-identity-file", type=Path)
    parser.add_argument("--production-repo", default=workflow.DEFAULT_PRODUCTION_REPO)
    parser.add_argument("--development-repo", default=workflow.DEFAULT_DEVELOPMENT_REPO)
    parser.add_argument("--shared-python", default=workflow.DEFAULT_SHARED_PYTHON)
    parser.add_argument("--workflow-config", default=workflow.DEFAULT_WORKFLOW_CONFIG)
    parser.add_argument("--released-tag")
    parser.add_argument("--port", default="/dev/ttyAMA0")
    parser.add_argument("--operator")
    parser.add_argument(
        "--firmware-state-path",
        default=(
            "/home/labcraft/.local/share/LabCraft/LabCraft Printer/"
            "development-workflow/firmware-state.json"
        ),
    )
    parser.add_argument("--attended-confirmation")
    parser.add_argument("--execute", action="store_true")
    parser.add_argument("--candidate-commit", action="append", default=[])
    parser.add_argument("--comparison-id", help="Stable UUID for the three LC-001 legacy roundtrips")
    parser.add_argument("--app-mcu-id", help="Single-use attended app-to-MCU suite UUID")
    parser.add_argument("--attended-c03-id", help="Single use startup qualification UUID")
    parser.add_argument("--attended-d12-id", help="Single use D01 and D02 dry regulator UUID")
    parser.add_argument("--attended-d04-id", help="Single use Water pickup, print and return UUID")
    parser.add_argument("--attended-d03-id", help="Single use dry D03 vacuum hold UUID")
    parser.add_argument("--attended-c04-id", help="Single use sustained qualification UUID")
    parser.add_argument("--app-state", help="Exact released state of the reviewed predecessor")
    parser.add_argument("--attended-c02-id", help="Single use powered C02 session UUID")
    parser.add_argument("--c02-state", help="Exact released state verified after C01")
    parser.add_argument("--c01-state", help="Initial released state for one inhibited C01 suite only")
    parser.add_argument("--inhibited-pair-state", help="Exact initial released state for the inhibited pair only")
    parser.add_argument("--production-service-id", help="Single-use passive Production service UUID")
    parser.add_argument("--pressure-freshness-id", help="Single-use attended LC-001 pressure diagnostic UUID")
    parser.add_argument("--attended-2019-id", help="Single-use Production motion session UUID")
    parser.add_argument("--attended-print-id", help="Single-use Production Water96 session UUID. Dry run checks "
                        "the local app commit, fixture binding path and firmware images.")
    parser.add_argument("--attended-pickup-id", help="Single-use Water96 slot 1 pickup and return without dispensing.")
    parser.add_argument("--attended-calibration-id", help="One Water96 slot 1 pickup with 200 uL, calibration, return and park. No array.")
    parser.add_argument("--array-diagnostics", choices=("passive", "checkpoints"),
                        help="Record shutdown metrics only or also request connected snapshots (array default)")
    parser.add_argument("--attended-array-id", help="One Water96 slot 1 pickup with 200 uL, imager calibration, "
                        "one 96-well array with Pause and Resume, return and park.")
    parser.add_argument("--attended-startup-id", help="Single-use app pressure startup and dry vacuum session")
    parser.add_argument("--attended-sustained-id", help="Single-use app 200-pair open-air session")
    parser.add_argument("--attended-regulators-id", help="Single-use LC-001 retained print limit recovery UUID")
    parser.add_argument("--attended-2002-id", help="Single-use head-free LC-001 motion session UUID")
    parser.add_argument("--attended-2104-id", help="Single-use LC-001 open-air pressure session UUID")
    parser.add_argument("--pressure-trains", type=int, default=1)
    parser.add_argument("--reduced-home", action="store_true")
    parser.add_argument("--staged-home", choices=("refuel", "print"))
    parser.add_argument("--timed-pilot-id", help="Single-use transaction UUID for a timed LC-001 SAFE pilot")
    parser.add_argument("--comparison-leg", type=int, choices=(1, 2, 3))
    parser.add_argument("--pilot-expires-utc")
    parser.add_argument("--pilot-machine-uuid")
    parser.add_argument("--recovery-of", type=Path, help="Original LC-001 receipt for attended release-only recovery. "
                        "Keep operator-print/water96.partial and telemetry.partial beside the archived Start refusal.")
    parser.add_argument("--rack-inspection", help="Session-specific confirmation after physical Water96 recovery")
    parser.add_argument("--bench-mode", action="store_true", help="Use qualified reversible LC-001 host isolation")
    parser.add_argument("--remote-session-root", default=DEFAULT_REMOTE_ROOT)
    parser.add_argument("--output-root", type=Path, default=DEFAULT_OUTPUT_ROOT)
    parser.add_argument("--retest-of", type=Path, help="Previous failed SAFE roundtrip report")
    control = parser.add_mutually_exclusive_group()
    control.add_argument("--status-of", type=Path, help="Read this session's Pi receipt and available Water96 observations without issuing commands")
    control.add_argument("--close-of", type=Path, help="Signal the owner to close this SAFE roundtrip")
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


ARCHIVED_START_RECEIPT = "e2aa8c5fcfb0c2c7dacd9b358a342bc42920076f6df3e19d5711929f283edb6c"


def interrupted_array_inspection(args, parent, recovery, receipt):
    """Validate an offline receipt. Live execution separately requires both declarations."""
    session = parent["transaction_id"]
    remote = parent["remote_roundtrip"]
    archived = hil.hil_archived_start(remote)
    if archived:
        if _sha256_bytes(receipt) != ARCHIVED_START_RECEIPT:
            raise FirmwareWorkflowError("Changed archived Water96 Windows receipt")
        hil.hil_check_start_files(args.recovery_of.resolve().parent)
    pilot_contract.check_stranded_array(remote, archived_start=archived)
    prior = parent["artifact_provenance"]
    development, released = prior["development"], prior["released"]
    pilot_contract.check_print_binding(vars(args), development["sha256"], released["tag_commit"], released["sha256"])
    if (parent["action"] != "attended-array" or parent["status"] != "failed"
            or session != parent["attended_array_id"] or session != remote["windows_transaction_id"]
            or not re.fullmatch("[0-9a-f]{64}", parent["motion_grant_sha256"])
            or hil.hil_report_sha256(remote) != remote["report_sha256"]
            or remote["stages"][0]["source_commit"] != development["commit"]
            or remote["stages"][0]["artifact_sha256"] != development["sha256"]
            or not re.fullmatch("[0-9a-f]{40}", development["commit"])
            or _sha256_bytes(_git_bytes(REPO_ROOT, f'{development["commit"]}:{ARTIFACT_RELATIVE_PATH}')) != development["sha256"]
            or collect_local_artifact_provenance(REPO_ROOT, head=_git_text(REPO_ROOT, "rev-parse", "HEAD"),
                                                 released_tag=args.released_tag)["released"] != released):
        raise FirmwareWorkflowError("Interrupted array receipt or pinned artifacts changed")
    inspection = hil.hil_rack_inspection(session, parent["motion_grant_sha256"], remote["report_sha256"], recovery)
    if args.rack_inspection != inspection["confirmation"] and (not args.dry_run or args.rack_inspection is not None):
        raise FirmwareWorkflowError("Fresh physical rack inspection for the original interrupted session required")
    return inspection if not args.dry_run else None


def inspected_release_verified(request, original, remote, postflight):
    """Require one verified release and the same durable state after custody ends."""
    decision = remote.get("rack_inspection") or {}
    exit_proof = remote.get("bench_exit", {}).get("result", {})
    released = remote.get("firmware_state_after") or {}
    state = postflight.get("firmware_state") or {}
    stages = remote.get("stages") or []
    if (any(decision.get(k) != v for k, v in request["rack_inspection"].items())
            or decision.get("operator") != request["operator"]
            or decision.get("boot") != original["lease"]["pi_boot_id"]
            or remote.get("final_evidence_verified") is not True or exit_proof.get("restored") is not True
            or state.get("valid") is not True or state.get("production_ready") is not True
            or state.get("role") != "released" or released.get("role") != "released"
            or type(released.get("revision")) is not int or released["revision"] != state.get("state_revision")
            or not re.fullmatch("[0-9a-f]{64}", released.get("sha256") or "")
            or released["sha256"] != state.get("sha256") or released["sha256"] != exit_proof.get("released_state_sha256")
            or len(stages) != 1):
        return False
    stage = stages[0]
    safe = stage.get("safe_validation") or {}
    return (stage.get("role") == "released-restore" and stage.get("status") == "passed"
            and stage.get("artifact_sha256") == request["released_artifact_sha256"]
            and stage.get("rom_identity", {}).get("predecessor_sha256") == request["development_artifact_sha256"]
            and safe.get("profile") == "SAFE" and safe.get("status") == "passed" and safe.get("result_count") == 30)


def main(argv: Sequence[str] | None = None) -> int:
    timing = SupervisorTiming()
    args = build_parser().parse_args(argv)
    c01 = args.c01_state is not None
    c02 = args.action == "attended-c02"
    app_scope = next((s for s in pilot_contract.APP_SCOPES if args.action == "attended-" + s), None)
    initial_state = (args.app_state if app_scope else args.c02_state if c02 else
                     args.c01_state if c01 else args.inhibited_pair_state)
    if args.operator is None and initial_state is None:
        args.operator = getpass.getuser()
    envelope = args.action == "attended-2019"
    motion = envelope or args.action == "attended-2002"
    water96 = args.action in pilot_contract.WATER96_ACTIONS
    printing = args.action == "attended-array"
    calibration = printing or args.action == "attended-calibration"
    pickup = args.action == "attended-pickup"
    water96_key = args.action.replace("attended-", "operator_")
    regulators = args.action == "attended-regulators"
    attended = args.action in pilot_contract.ATTENDED_FIXTURES
    pilot = attended or args.action == "safe-pilot"
    if not args.released_tag:
        if pilot:
            print("SAFE pilot requires the explicitly granted recovery release tag.", file=sys.stderr)
            return 1
        args.released_tag = DEFAULT_RELEASED_TAG
    try:
        recovery_parent = None
        if printing:
            args.array_diagnostics = args.array_diagnostics or "checkpoints"
        elif args.array_diagnostics is not None:
            raise FirmwareWorkflowError("Array diagnostics require an attended array")
        inspection = None
        if args.rack_inspection is not None and not args.recovery_of:
            raise FirmwareWorkflowError("Rack inspection requires the original interrupted array report")
        comparison_key = None
        if args.production_service_id is not None and args.app_mcu_id is not None:
            raise FirmwareWorkflowError("Choose one idle session suite")
        idle_id = pilot_contract.idle_session_id(vars(args))
        idle_confirmation = pilot_contract.PRODUCTION_SERVICE_CONFIRMATION if args.production_service_id else pilot_contract.APP_MCU_CONFIRMATION
        if (bool(app_scope) != (args.app_state is not None)
                or (app_scope and (c01 or idle_id is not None or args.inhibited_pair_state is not None
                    or not (args.operator or "").strip() or not pilot_contract.app_ready(app_scope)
                    or initial_state != pilot_contract.app_prior(app_scope)["state"]))):
            raise FirmwareWorkflowError("App qualification needs an exclusive pin, fresh operator and reviewed predecessor")
        if (c02 != (args.c02_state is not None) or c02 != (args.attended_c02_id is not None)
                or (c02 and (idle_id is not None or c01 or args.inhibited_pair_state is not None
                    or not (args.operator or "").strip() or pilot_contract.C02_PARENT is None
                    or initial_state != pilot_contract.C02_PRIOR["state"]))):
            raise FirmwareWorkflowError("C02 requires an approved parent, C01 state, operator and exclusive grant")
        if c01 and args.inhibited_pair_state is not None:
            raise FirmwareWorkflowError("Choose one passive grant")
        if initial_state is not None and not c02 and not app_scope:
            if (not args.production_service_id or not re.fullmatch("[0-9a-f]{64}", initial_state)
                    or (pilot_contract.C01_PARENT if c01 else pilot_contract.INHIBITED_PARENT) is None):
                if c01:
                    raise FirmwareWorkflowError("C01 has no approved firmware or initial state")
                raise FirmwareWorkflowError("Inhibited pair has no approved firmware or initial state")
            if not (args.operator or "").strip():
                raise FirmwareWorkflowError(("C01" if c01 else "Inhibited pair") + " requires a fresh operator")
            idle_confirmation = pilot_contract.C01_CONFIRMATION if c01 else pilot_contract.INHIBITED_CONFIRMATION
        if idle_id is not None and (
                args.action != "safe-pilot" or not args.bench_mode or str(UUID(idle_id)) != idle_id
                or (not args.dry_run and args.attended_confirmation != idle_confirmation)
                or any((args.pressure_freshness_id, args.attended_2104_id, args.attended_2002_id, args.timed_pilot_id, args.comparison_id,
                        args.comparison_leg, args.recovery_of, args.retest_of, args.status_of, args.close_of))):
            raise FirmwareWorkflowError("The idle qualification suite needs its own attended LC-001 grant")
        attended_id = pilot_contract.fixture_grant(args.action, vars(args), preview=args.dry_run)
        if attended_id:
            if (not attended or not attended_id or str(UUID(attended_id)) != attended_id
                    or any((args.pressure_freshness_id, args.timed_pilot_id, args.comparison_id, args.comparison_leg,
                            args.recovery_of, args.retest_of, args.status_of, args.close_of))):
                raise FirmwareWorkflowError("The attended diagnostic requires its own fixture grant and single-use session UUID")
        if args.pressure_freshness_id is not None and (
                args.action != "safe-pilot" or not args.bench_mode or args.timed_pilot_id or args.comparison_id
                or args.comparison_leg or args.recovery_of or args.close_of or args.status_of or args.retest_of
                or str(UUID(args.pressure_freshness_id)) != args.pressure_freshness_id):
            raise FirmwareWorkflowError("Pressure diagnostic requires its own single-use attended LC-001 bench session")
        if args.timed_pilot_id is not None:
            if (args.action != "safe-pilot" or not args.bench_mode or args.comparison_id is not None
                    or args.comparison_leg is not None or str(UUID(args.timed_pilot_id)) != args.timed_pilot_id):
                raise FirmwareWorkflowError("Timed pilot requires one canonical UUID and the LC-001 bench SAFE action")
        if args.comparison_id is not None or args.comparison_leg is not None:
            if args.action != "safe-pilot" or not args.bench_mode or not args.comparison_id:
                raise FirmwareWorkflowError("Legacy comparison requires an LC-001 bench SAFE grant")
            comparison_key = pilot_contract.comparison_session(args.comparison_id, args.comparison_leg)
        if args.recovery_of:
            if (args.action != "restore-released" or not args.bench_mode or not (args.execute or args.dry_run) or args.released_tag != "v1.3.1"
                    or args.candidate_commit or args.close_of or args.status_of or args.retest_of or args.pilot_machine_uuid
                    or args.port != "/dev/ttyAMA0"):
                raise FirmwareWorkflowError("Attended LC-001 recovery requires release-only authority and the original report")
            if not args.dry_run or args.pilot_expires_utc:
                pilot_contract.pilot_seconds_left(args.pilot_expires_utc)
            receipt = args.recovery_of.read_bytes()
            recovery_parent = json.loads(receipt)
            remote = recovery_parent["remote_roundtrip"]
            stranded = recovery_parent["action"] == "attended-array" and remote["final_firmware_role"] == "development"
            if args.rack_inspection is not None and not stranded:
                raise FirmwareWorkflowError("Rack inspection is restricted to an interrupted Water96 array")
            if recovery_parent["action"] == "attended-print" and args.attended_confirmation != pilot_contract.PRINT_RECOVERY:
                raise FirmwareWorkflowError("Fresh unloaded, vented, stationary and inhibited confirmation required")
            if recovery_parent["action"] == "attended-pickup" and args.attended_confirmation != pilot_contract.PICKUP_RECOVERY:
                raise FirmwareWorkflowError("Fresh pickup recovery clearance required")
            if recovery_parent["action"] == "attended-calibration" and args.attended_confirmation != pilot_contract.CALIBRATION_RECOVERY:
                raise FirmwareWorkflowError("Fresh calibration recovery clearance required")
            if (recovery_parent["action"] == "attended-array" and args.attended_confirmation != pilot_contract.ARRAY_RECOVERY
                    and not (stranded and args.dry_run and args.attended_confirmation is None)):
                raise FirmwareWorkflowError("Fresh array recovery clearance required")
            if recovery_parent["action"] == "attended-2019" and args.attended_confirmation != pilot_contract.RECOVER_2019:
                raise FirmwareWorkflowError("Fresh standstill and inhibited-power confirmation required for 2019 recovery")
            if (recovery_parent["schema_name"] != SCHEMA_NAME or recovery_parent["action"] not in ("safe-pilot", "attended-2019", *pilot_contract.WATER96_ACTIONS)
                    or recovery_parent["pi_target"] != [args.pi_user, args.pi_host] or not remote.get("bench_entry")
                    or (not stranded and remote["final_firmware_role"] != "recovery-required") or
                    str(UUID(recovery_parent["transaction_id"])) != remote["transaction_id"]):
                raise FirmwareWorkflowError("Original report does not identify a stranded bench pilot on this target")
            if stranded:
                inspection = interrupted_array_inspection(args, recovery_parent, str(uuid4()), receipt)
        if args.bench_mode and ((not pilot and args.action != "pilot-lock-status" and not recovery_parent) or args.pi_user != "labcraft"
                                or args.production_repo != workflow.DEFAULT_PRODUCTION_REPO):
            raise FirmwareWorkflowError("Bench mode requires the LC-001 pilot or lock qualification")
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
        if pilot:
            if args.bench_mode and (args.pilot_machine_uuid != pilot_contract.LC001_MACHINE_UUID
                                    or args.released_tag != "v1.3.1"):
                raise FirmwareWorkflowError("Bench pilot requires the LC-001 UUID and v1.3.1 release")
            if len(args.candidate_commit) != (1 if args.pressure_freshness_id or attended or idle_id else 2) or (not args.dry_run and not args.execute):
                raise FirmwareWorkflowError("Pilot requires the exact candidate count and explicit execution authority.")
            if (not args.pilot_machine_uuid or str(UUID(args.pilot_machine_uuid)) != args.pilot_machine_uuid
                    or args.port != "/dev/ttyAMA0" or args.production_repo != workflow.DEFAULT_PRODUCTION_REPO):
                raise FirmwareWorkflowError("SAFE pilot requires the granted machine UUID, wired UART and protected checkout")
            if not args.dry_run or args.pilot_expires_utc:
                pilot_contract.pilot_seconds_left(args.pilot_expires_utc)
            if water96:
                head = _git_text(REPO_ROOT, "rev-parse", "HEAD")
                if args.candidate_commit != [head]:
                    raise FirmwareWorkflowError("Water96 requires exactly the current app HEAD")
                preview = collect_local_artifact_provenance(REPO_ROOT, head=head, released_tag=args.released_tag)
                restore = preview["released"]
                pilot_contract.check_print_binding(vars(args), preview["development"]["sha256"],
                                                   restore["tag_commit"], restore["sha256"])
        elif not recovery_parent and (args.candidate_commit or args.pilot_expires_utc or args.pilot_machine_uuid or
                                      (args.action != "activate-development" and args.execute)):
            raise FirmwareWorkflowError("Pilot options require the SAFE pilot action.")
        if args.retest_of is not None and args.action != "roundtrip":
            raise FirmwareWorkflowError("Retest evidence is supported only for the fixed SAFE roundtrip.")
        if (args.status_of or args.close_of) and (args.action != "roundtrip" or args.retest_of or args.execute):
            raise FirmwareWorkflowError("Session control cannot be combined with a new firmware action.")
    except (OSError, KeyError, TypeError, ValueError, FirmwareWorkflowError, workflow.WorkflowError) as exc:
        print(f"Firmware workflow failed: {exc}", file=sys.stderr)
        return 1

    if args.dry_run:
        if args.action == "pilot-lock-status":
            print("DRY RUN LC-001 bench enter, contention check and verified exit" if args.bench_mode else
                  "DRY RUN read-only installed app, updater, DFU and machine lock inventory")
            return 0
        if pilot:
            try:
                plan = local_pilot_images(args.candidate_commit, args.released_tag, _git_text(REPO_ROOT, "rev-parse", "HEAD"),
                                          production_action=pilot_contract.production_action(vars(args)),
                                          single_candidate=bool(args.pressure_freshness_id or attended or idle_id),
                                          production_service=bool(args.production_service_id),
                                          inhibited_pair=args.inhibited_pair_state is not None, c01=c01, c02=c02, app_scope=app_scope,
                                          pressure_trains=args.pressure_trains if args.attended_2104_id else None,
                                          reduced_home=args.reduced_home, staged_home=args.staged_home)
                if regulators and plan[0]["sha256"] != pilot_contract.M45_RECOVERY_IMAGE:
                    raise FirmwareWorkflowError("Regulator recovery requires the exact reviewed Pressure image")
            except (ValueError, FirmwareWorkflowError) as exc:
                print(str(exc), file=sys.stderr)
                return 1
            sequence = (["candidate SAFE", "pressure freshness (UART only)", "release SAFE"]
                        if args.pressure_freshness_id else ["A", "B", "A", "release"])
            if args.app_mcu_id:
                sequence = ["candidate SAFE", "app reconnect and CLEAR", "same-image SAFE witness", "release SAFE"]
            if args.production_service_id:
                sequence = ["candidate SAFE", "SAFE 1054, 2210, 2090, reject 1049", "same-image SAFE witness", "release SAFE"]
            if initial_state is not None:
                sequence = pilot_contract.qualification_plan(plan[0], c01=c01, c02=c02, app_scope=app_scope)["sequence"]
            if comparison_key:
                sequence = {1: ["A", "release"], 2: ["B", "release"], 3: ["A", "retest A (UART only)", "release"]}[args.comparison_leg]
            if attended and not c02 and not app_scope:
                sequence = ["candidate SAFE", "SAFE capability probe", "head-free motion 2002" if motion else "FULL regulator homes and open-air 2104 with post-idle trace export", "release SAFE"]
                if args.pressure_trains > 1:
                    sequence = [sequence[0], *(sequence[1:3] * args.pressure_trains), sequence[-1]]
                if args.staged_home:
                    sequence[2] += ", " + pilot_contract.staged_description(args.staged_home)
                if args.reduced_home:
                    for i, port in enumerate(("refuel", "print")[:args.pressure_trains]):
                        sequence[2 + i * 2] += " with reduced-threshold automatic " + port + " home"
            if envelope:
                sequence = ["candidate SAFE", "confirm powered empty fixture", "SAFE capability probe", "2019 with live long-Z clearance",
                            "confirm standstill and physically inhibited motor power", "release SAFE"]
            if calibration:
                sequence = ["candidate SAFE", "confirm 200 uL Water in slot 1, imager and automatic Home",
                            "observe Home and verify pickup",
                            ("imager calibration, one Start with a bounded wait for pending printer updates "
                             "and fresh idle confirmation, one 96-well array with one Pause and Resume")
                            if printing else "imager calibration only, no array",
                            "verify return then park", "disconnect and confirm unloaded, vented and inhibited", "release SAFE"]
            elif pickup:
                sequence = ["candidate SAFE", "confirm ready for automatic Home", "observe Home and enter actual Water volume",
                            "slot 1 pickup and return without dispensing, verify grip and return in person",
                            "disconnect and confirm unloaded, vented and inhibited", "release SAFE"]
            elif water96:
                sequence = ["candidate SAFE", "print fixture confirmation",
                            "operator connects, enables motors and Homes empty, then selects Well Plate > Load Water96",
                            "operator checks slot 1 pickup, applies calibration and prints with Pause and Resume",
                            "close app and confirm unloaded, vented and inhibited", "release SAFE"]
            if args.action in pilot_contract.APP_PRESSURE:
                from qualification.hil import attended as pressure_trials
                sequence = pilot_contract.app_pressure_preview(args.action, plan[0]["sha256"])
                pressure_preview = pressure_trials.select(args.action).preview()
            if regulators:
                sequence = ["candidate SAFE", "verify retained print limit", "confirm Clear Queue",
                            "confirm Rehome Regulators", "same-image SAFE witness", "release SAFE"]
            profile = pilot_contract.pressure_profile(
                args.action, plan[0]["sha256"], production_service=bool(args.production_service_id))
            print(json.dumps({"action": args.action, "sequence": sequence,
                              "candidate_waits_for_idle_status": profile["candidate_waits_for_idle_status"],
                              **({"array_diagnostics": args.array_diagnostics, "on_imager_timeout": [
                                  "fail the array without retrying the trigger",
                                  "verify camera and profile shutdown and both regulators off",
                                  "confirm grip and clearance before Unload",
                                  "confirm seating and clearance before Home Position",
                                  "preserve the hold on any uncertainty",
                              ], "on_preprint_failure": [
                                  "no eligible fresh measurement requires matching invalid results for every captured sweep pressure before Apply",
                                  "array preflight rejected the print for a pressure or pulse-width mismatch before Start",
                                  "a refused Start consumes the single click and fails the run. Require fresh proof of no dispatch and never retry",
                                  "only in the same session before array dispatch, verify camera and profile shutdown and both regulators off",
                                  "confirm grip before Unload and seating before Home Position, verify clearance at each step",
                                  "preserve the hold after dispatch, revocation, or any uncertainty",
                              ]} if printing else {}),
                              **({"release_commit": restore["tag_commit"], "release_sha256": restore["sha256"],
                                  "workflow_config": args.workflow_config} if water96 else {}),
                              **({"hil_pressure": pressure_preview} if args.action in pilot_contract.APP_PRESSURE else {}),
                              **({"optimized_session": pilot_contract.LC001_OPTIMIZED_SESSION,
                                  "leg_transaction": comparison_key} if comparison_key else {}),
                              "target_policy": pilot_contract.LC001_WIRED_POLICY if args.bench_mode else "rom-serial-and-port",
                              "machine_uuid": args.pilot_machine_uuid, "candidates": plan,
                              "release": args.released_tag, "recovery_reserve_s": pilot_contract.PILOT_RECOVERY_RESERVE_S}, indent=2))
            return 0
        if args.status_of or args.close_of:
            print("DRY RUN Pi session close signal" if args.close_of else "DRY RUN read-only Pi session receipt lookup")
            return 0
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
            if recovery_parent and stranded:
                print(f"Interrupted Water96 session {recovery_parent['transaction_id']}. Physical recovery and live inspection required.")
                if recovery_parent["transaction_id"] == hil.ARCHIVED_START_SESSION:
                    print("Archived Start refusal and both local partial files matched. Release only. No return or retry.")
                print("Original journal, boot, bench, rack, controller and firmware state have not been checked offline.")
            print("Exact action: released restore plus SAFE")
        else:
            print("ATTENDED action: activate development firmware plus SAFE")
        print("No SSH call, flash, or evidence write was performed.")
        return 0
    if shutil.which("ssh") is None:
        print("Firmware workflow failed: ssh is unavailable.", file=sys.stderr)
        return 1

    if args.action == "pilot-lock-status":
        try:
            inventory = {"action": args.action}
            water = None
            if args.bench_mode:
                inventory.update(bench_mode=True, bench_sha256=_sha256_bytes(_git_bytes(REPO_ROOT, "HEAD:tools/lc001_bench.py")),
                                 windows_transaction_id=str(uuid4()))
                image = _sha256_bytes(_git_bytes(REPO_ROOT, "HEAD:" + ARTIFACT_RELATIVE_PATH))
                if image in pilot_contract.monitored_images():
                    commit = _git_text(REPO_ROOT, "rev-parse", "HEAD")
                    if _git_text(REPO_ROOT, "status", "--porcelain=v1", "--untracked-files=all"):
                        raise FirmwareWorkflowError("Inhibited lock trial requires a clean checkout")
                    water = pilot_contract.water_lock_review(REPO_ROOT, commit, image, _git_text, _git_bytes)
                    inventory["inhibited_observer_commit"] = commit
            result = run_remote_roundtrip(pi_host=args.pi_host, pi_user=args.pi_user, identity_file=identity,
                                          request=inventory, timeout_seconds=100)
            if args.bench_mode:
                print(json.dumps(result, indent=2))
                if "inhibited_observer_commit" in inventory:
                    debug_adapter.verify_debug_probe(result, inventory["inhibited_observer_commit"])
                    if water:
                        pilot_contract.check_water_trial(result, water, inventory["windows_transaction_id"])
                return 0 if result["exit"]["result"]["restored"] else 2
            rows = {}
            for path in pilot_contract.PILOT_GUARD_FILES:
                expected = _sha256_bytes(_git_bytes(REPO_ROOT, f"HEAD:{path}"))
                actual = result["files"][path]
                rows[path] = {"expected": expected, "installed": actual, "matches": actual == expected}
            print(json.dumps({"production_head": result["production_head"], "files": rows}, indent=2))
            return 0 if all(r["matches"] for r in rows.values()) else 2
        except (OSError, KeyError, ValueError, FirmwareWorkflowError) as exc:
            print(f"Pilot lock inventory failed: {exc}", file=sys.stderr)
            return 1

    if args.status_of or args.close_of:
        try:
            original = json.loads((args.status_of or args.close_of).read_bytes())
            if original["schema_name"] != SCHEMA_NAME or original["pi_target"] != [args.pi_user, args.pi_host]:
                raise ValueError("report target or schema differs")
            session_id = str(UUID(original["transaction_id"]))
            if args.close_of and original.get("action") not in {"roundtrip", "safe-pilot", *pilot_contract.ATTENDED_FIXTURES}:
                raise ValueError("only a SAFE roundtrip or pilot can be closed through this interface")
            operation = "session-close" if args.close_of else "session-status"
            lookup = {"action": operation, "windows_transaction_id": session_id}
            if args.status_of and original.get("action") in pilot_contract.WATER96_ACTIONS:
                lookup["print_grant_sha256"] = original.get("motion_grant_sha256")
            result = run_remote_roundtrip(pi_host=args.pi_host, pi_user=args.pi_user, identity_file=identity,
                                          request=lookup)
            if result.get("session_id") != session_id:
                raise ValueError("Pi session receipt identity differs")
            if args.status_of and original.get("motion_grant_sha256"):
                remote = motion_receipt(result, session_id, original["motion_grant_sha256"], original["action"])
                if remote is not None:
                    directory = args.status_of.resolve().parent
                    if (directory in (Path(directory.anchor), Path.home())
                            or any((p / ".git").exists() for p in (directory, *directory.parents))):
                        raise ValueError("Collected evidence requires an external session directory")
                    collected = directory / "observed-roundtrip.json"
                    workflow._atomic_json(collected, dict(original, status="retrieved", remote_roundtrip=remote,
                                                          journal_state=result["state"]))
                    print(f"Retrieved Pi evidence: {collected}", file=sys.stderr)
            print(json.dumps(result, indent=2))
            return 0 if result.get("state") != "unknown" else 2
        except (OSError, KeyError, TypeError, ValueError, FirmwareWorkflowError) as exc:
            print(f"Firmware session lookup failed: {exc}", file=sys.stderr)
            return 1

    report = build_local_report()
    if printing:
        report["array_diagnostics"] = args.array_diagnostics
    if inspection:
        report["transaction_id"] = inspection["recovery"]
    if attended:
        report.update(transaction_id=attended_id)
        report[pilot_contract.ATTENDED_FIXTURES[args.action][0]] = attended_id
    if args.app_mcu_id:
        report.update(transaction_id=args.app_mcu_id, app_mcu_id=args.app_mcu_id)
    if args.production_service_id:
        report.update(transaction_id=idle_id, production_service_id=idle_id)
    if args.pressure_freshness_id:
        report.update(transaction_id=args.pressure_freshness_id, pressure_freshness_id=args.pressure_freshness_id)
    if args.timed_pilot_id:
        report["transaction_id"] = args.timed_pilot_id
    if comparison_key:
        report.update(transaction_id=comparison_key, comparison_id=args.comparison_id, comparison_leg=args.comparison_leg)
    report["action"] = args.action
    report["pi_target"] = [args.pi_user, args.pi_host]
    recovery_inventory = {"bench_inventory": True} if recovery_parent else {}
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
                **recovery_inventory,
            )
            report["preflight_pi"] = pre_remote
        blockers, _warnings = workflow.classify_status(local, pre_remote)
        development = pre_remote.get("development_worktree") or {}
        if blockers:
            raise FirmwareWorkflowError(
                "General development preflight is blocked: "
                + ", ".join(str(item["code"]) for item in blockers)
            )
        runner_commit = str(local["head"])
        if recovery_parent:
            runner_commit = recovery_parent["artifact_provenance"]["development"]["commit"]
            if (not re.fullmatch("[0-9a-f]{40}", runner_commit) or
                    _git_text(REPO_ROOT, "merge-base", runner_commit, str(local["head"])) != runner_commit or
                    pre_remote["development_machine_data"]["selected"]["machine_uuid"] != pilot_contract.LC001_MACHINE_UUID):
                raise FirmwareWorkflowError("Recovery runner is outside the pushed history or printer identity differs")
            report["recovery_of"] = recovery_parent["transaction_id"]
            report["pinned_runner_commit"] = runner_commit
        if (
            development.get("state") != "registered_clean"
            or development.get("head") != runner_commit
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
            pilot_contract.check_production_binding(vars(args), provenance["development"]["sha256"],
                                                    provenance["released"]["tag_commit"], provenance["released"]["sha256"])
            if (args.action != "restore-released" and initial_state is None
                    and pilot_contract.reserved_pair_image(provenance["development"]["sha256"])):
                raise FirmwareWorkflowError(pilot_contract.reserved_message(provenance["development"]["sha256"]))
            if pilot:
                if pre_remote["development_machine_data"]["selected"]["machine_uuid"] != args.pilot_machine_uuid:
                    raise FirmwareWorkflowError("Pi machine UUID differs from the operator grant")
                report["pilot_candidates"] = local_pilot_images(args.candidate_commit, args.released_tag, str(local["head"]),
                    production_action=pilot_contract.production_action(vars(args)),
                    single_candidate=bool(args.pressure_freshness_id or attended or idle_id),
                    production_service=bool(args.production_service_id),
                    inhibited_pair=args.inhibited_pair_state is not None, c01=c01, c02=c02, app_scope=app_scope,
                    pressure_trains=args.pressure_trains if args.attended_2104_id else None, reduced_home=args.reduced_home, staged_home=args.staged_home)
                report["pilot_expires_utc"] = args.pilot_expires_utc
                if args.action in pilot_contract.APP_PRESSURE:
                    from qualification.hil import attended as pressure_trials
                    pilot_contract.app_pressure_preview(args.action, report["pilot_candidates"][0]["sha256"])
                    report["hil_pressure"] = pressure_trials.select(args.action).identity()
                if regulators and report["pilot_candidates"][0]["sha256"] != pilot_contract.M45_RECOVERY_IMAGE:
                    raise FirmwareWorkflowError("Regulator recovery requires the exact reviewed Pressure image")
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
        print(f"Session {report['transaction_id']} evidence: {report_path}", flush=True)
        workflow_config = pre_remote.get("workflow_config") or {}
        if not workflow_config.get("valid") or not isinstance(workflow_config.get("payload"), Mapping):
            raise FirmwareWorkflowError("Persisted workflow configuration is not valid/hash-bound.")
        production = pre_remote.get("production_worktree") or {}
        pre_invariant = workflow.canonical_sha256(workflow.launch_invariant_payload(pre_remote))
        request = {
            "action": args.action,
            "windows_transaction_id": report["transaction_id"],
            "retest_of_transaction_id": report.get("retest_of", {}).get("transaction_id"),
            "machine_uuid": pre_remote["development_machine_data"]["selected"]["machine_uuid"],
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
            "expected_commit": runner_commit,
            "expected_production_head": production["head"],
            "expected_production_branch": production["branch"],
            "artifact_relative_path": ARTIFACT_RELATIVE_PATH,
            "development_artifact_sha256": provenance["development"]["sha256"],
            "released_tag": args.released_tag,
            "released_tag_commit": provenance["released"]["tag_commit"],
            "released_artifact_sha256": provenance["released"]["sha256"],
            "firmware_state_path": args.firmware_state_path,
        }
        if pilot:
            request.update(pilot_candidates=report["pilot_candidates"], pilot_expires_utc=args.pilot_expires_utc)
            if printing:
                request["array_diagnostics"] = args.array_diagnostics
            if args.action in pilot_contract.APP_PRESSURE:
                request["hil_pressure"] = report["hil_pressure"]
            if attended:
                request[pilot_contract.ATTENDED_FIXTURES[args.action][0]] = attended_id
                request["attended_confirmation"] = args.attended_confirmation
                if args.action == "attended-2104":
                    request["pressure_trains"] = args.pressure_trains
                    if args.staged_home:
                        request["staged_home"] = args.staged_home
                    if args.reduced_home:
                        request["reduced_home"] = True
            if comparison_key:
                request.update(comparison_id=args.comparison_id, comparison_leg=args.comparison_leg)
            if args.app_mcu_id:
                request.update(app_mcu_id=args.app_mcu_id, attended_confirmation=args.attended_confirmation)
            if args.production_service_id:
                request.update(production_service_id=idle_id, attended_confirmation=args.attended_confirmation)
            if args.pressure_freshness_id:
                request["pressure_freshness_id"] = args.pressure_freshness_id
            if args.timed_pilot_id:
                request["timed_pilot_id"] = args.timed_pilot_id
            if args.bench_mode:
                request.update(bench_mode=True, pilot_target_policy=pilot_contract.LC001_WIRED_POLICY,
                               bench_sha256=_sha256_bytes(_git_bytes(REPO_ROOT, "HEAD:tools/lc001_bench.py")))
        if initial_state is not None:
            if pre_remote["firmware_state"]["sha256"] != initial_state:
                raise FirmwareWorkflowError("Inhibited initial state changed after preflight")
            plan = pilot_contract.qualification_plan(report["pilot_candidates"][0], c01=c01, c02=c02, app_scope=app_scope)
            request[app_scope or ("c02" if c02 else "c01" if c01 else "inhibited_pair")] = dict(plan=plan, released_state=initial_state)
            if app_scope == "d04":
                sys.path.insert(0, str(REPO_ROOT))
                from tools.qualification.hil.d04_launcher import status_binding
                from tools.qualification.hil.d04_qualification import check_recipe
                check_recipe()
                request["d04"]["status"] = status_binding(
                    workflow.build_report(action="status", local=local, remote=pre_remote))
            pilot_contract.check_inhibited_request(request)
            report["inhibited_grant_sha256"] = hil_digest(pilot_contract.candidate_grant(request, 1))
            workflow._atomic_json(report_path, report)
        if recovery_parent:
            prior = recovery_parent["artifact_provenance"]
            if inspection:
                request["rack_inspection"] = inspection
            original_sha = _sha256_bytes(_git_bytes(REPO_ROOT, f"{runner_commit}:{ARTIFACT_RELATIVE_PATH}"))
            if original_sha != prior["development"]["sha256"] or provenance["released"] != prior["released"]:
                raise FirmwareWorkflowError("Original runner or pinned recovery release provenance changed")
            if recovery_parent["action"] in ("attended-2019", *pilot_contract.WATER96_ACTIONS):
                request.update(motion_recovery=True, pilot_target_policy=pilot_contract.LC001_WIRED_POLICY,
                               attended_confirmation=args.attended_confirmation)
            request.update(recovery_of=report["recovery_of"], bench_mode=True, pilot_expires_utc=args.pilot_expires_utc,
                           development_artifact_sha256=original_sha, recovery_controller_commit=local["head"],
                           bench_sha256=_sha256_bytes(_git_bytes(REPO_ROOT, f"{runner_commit}:tools/lc001_bench.py")),
                           recovery_dfu_sha256=_sha256_bytes(_git_bytes(REPO_ROOT, "HEAD:tools/lc001_restore_dfu.py")))
        if pilot_contract.requires_windows_heartbeat(request):
            report["windows_attendance"] = {}
        connection = dict(pi_host=args.pi_host, pi_user=args.pi_user, identity_file=identity)
        if envelope or water96:
            grant_sha = hil_digest(pilot_contract.candidate_grant(request, 1))
            report["motion_grant_sha256"] = grant_sha
            workflow._atomic_json(report_path, report)
            # Observation may continue briefly after expiry. Only the Pi can grant work.
            expiry = datetime.fromisoformat(args.pilot_expires_utc.replace("Z", "+00:00"))
            observe_until = time.monotonic() + (expiry - datetime.now(timezone.utc)).total_seconds() + 60
        if calibration:
            print("Watch the operator terminal. Confirming 200 uL Water in slot 1 starts Home. Observe Y backoff. "
                  "Check grip before imager calibration and return before park. "
                  + ("One 96-well array with automatic Pause and Resume." if printing else "No array printing."), flush=True)
        elif pickup:
            print("Watch the operator terminal. Confirming the fixture starts automatic Home. Observe Y backoff, "
                  "enter the actual volume and verify pickup and return in person. No dispensing.", flush=True)
        elif water96:
            print("Watch the operator terminal for both physical checks. The Pi app waits for you. "
                  "After the fixture check and app launch, connect, enable motors and Home empty. "
                  "Then choose Well Plate > Load Water96. Check slot 1 pickup and apply the measured "
                  "head calibration before printing. Pause once and Resume.", flush=True)
        with timing.phase("pi_firmware_transaction"):
            try:
                remote_result = run_remote_roundtrip(**connection, request=request, timeout_seconds=2760 if pilot else 720,
                                                     attendance_trace=report.get("windows_attendance"))
            except FirmwareWorkflowError as exc:
                if not (envelope or water96):
                    raise
                # A terminated Windows ssh.exe or a torn reply may also have
                # a generic exit status. Resolve uncertainty only by lookup.
                report["observer_reply_error"] = str(exc)
                workflow._atomic_json(report_path, report)
                print(f"Missing Pi reply. Looking up original session {report['transaction_id']}.", flush=True)
                remote_result = reconnect_motion_observer(report["transaction_id"], grant_sha, observe_until, connection, args.action)
        if ((water96 and remote_result.get("action") != args.action)
                or remote_result.get("transaction_id") != report["transaction_id"]
                or remote_result.get("windows_transaction_id") != report["transaction_id"]):
            raise FirmwareWorkflowError("Pi reply belongs to a different firmware request.")
        report["remote_roundtrip"] = remote_result
        if envelope or water96 or app_scope == "d04":
            workflow._atomic_json(report_path, report)
        parent = report.get("retest_of")
        stages = remote_result.get("stages") or []
        if args.action == "safe-pilot" and len(stages) >= 2 and stages[0].get("status") == "failed":
            crash = stages[0]
            capture = crash.get("collector_evidence", {}).get("reset_capture") or {}
            elapsed = fault_to_corrected_verdict_ms({"pi_boot_id": crash.get("pi_boot_id"),
                "fault_observed_monotonic_s": capture.get("observed_monotonic_s")}, stages[1])
            if elapsed is not None:
                report["fault_to_corrected_safe_ms"] = elapsed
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
                **recovery_inventory,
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
        if inspection and report["status"] == "passed" and not inspected_release_verified(
                request, recovery_parent["remote_roundtrip"], remote_result, post_remote):
            report.update(status="failed", failure="Missing physical inspection or verified release-only recovery receipt")
        if app_scope == "d04" and (report["status"] == "passed"
                                   or remote_result.get("attended_d04", {}).get("service")):
            sys.path.insert(0, str(REPO_ROOT / "FreeRTOS-interface"))
            from tools.qualification.hil.d04_evidence import replay as replay_water
            try:
                if pre_invariant != post_invariant:
                    raise ValueError("Water preflight changed")
                report["water_replay"] = replay_water(
                    remote_result, plan, attended_id, args.operator.strip(), post_remote["firmware_state"]["sha256"],
                    image=_git_bytes(REPO_ROOT, f"{runner_commit}:{ARTIFACT_RELATIVE_PATH}"),
                    confirmation=args.attended_confirmation, grant_sha256=report["inhibited_grant_sha256"])
            except (KeyError, TypeError, ValueError, IndexError, RuntimeError) as exc:
                raise FirmwareWorkflowError(f"Water replay failed: {exc}") from exc
        elif initial_state is not None and report["status"] == "passed":
            if (remote_result[args.action.replace("-", "_") if c02 or app_scope else "production_service"]["parent"]["grant"] != report["inhibited_grant_sha256"]
                    or remote_result["attendance"]["status"] != "live"):
                raise FirmwareWorkflowError("Changed qualification grant or lost attendance")
            if c01 or c02 or app_scope:
                sys.path.insert(0, str(REPO_ROOT))
                from tools.qualification.hil.inhibited_evidence import replay
                try:
                    replay(remote_result, plan, attended_id if c02 or app_scope else idle_id, args.operator.strip(), post_remote["firmware_state"]["sha256"])
                except (KeyError, TypeError, ValueError) as exc:
                    raise FirmwareWorkflowError(f"Qualification release or evidence verification failed: {exc}") from exc
        if (pickup or calibration) and report["status"] == "passed":
            trial = remote_result.get(water96_key) or {}
            if (trial.get("status") != "passed" or trial.get("role") != water96_key.replace("_", "-")
                    or (calibration and not trial.get("experiment"))):
                raise FirmwareWorkflowError(f"Missing {water96_key} verdict")
            if printing:
                if trial.get("array_diagnostics") != args.array_diagnostics:
                    raise FirmwareWorkflowError("Water96 array diagnostic grant mismatch")
                pilot_contract.check_array_receipt(trial)
            else:
                pilot_contract.check_pickup(trial.get("steps"), calibration=calibration)
        if pilot and report["status"] == "passed":
            pilot_contract.campaign_startup(remote_result, args.action, report["pilot_candidates"][0]["sha256"],
                                            production_service=bool(args.production_service_id))
        report["timing"] = timing.snapshot()
        workflow._atomic_json(report_path, report)
        if initial_state is not None and remote_result.get("failure"):
            print(remote_result["failure"], file=sys.stderr)
        if water96:
            trial = remote_result.get(water96_key) or {}
            label = "Water96 array" if printing else "Water96 calibration" if calibration else "Water96 pickup" if pickup else "Water96"
            print(f"{label} session: {report['status'].upper()}")
            print(f"App result: {trial.get('status', 'not started')}")
            if "performance" in remote_result:
                performance = remote_result["performance"]
                print(f"Telemetry coverage: {performance.get('coverage', 'unknown')}")
                if printing:
                    print(f"Array diagnostics: {args.array_diagnostics}")
                    print(f"MCU shutdown evidence: {performance.get('mcu', {}).get('coverage', 'unavailable')}")
                    if args.array_diagnostics == "checkpoints":
                        snapshots = performance.get("diagnostics", {})
                        print(f"Connected snapshots: {snapshots.get('coverage', 'unavailable')} "
                              f"({len(snapshots.get('stages', []))} stages recorded)")
            if trial.get("error"):
                print(f"App detail: {trial['error']}")
            diagnostic = trial.get("diagnostic") or {}
            if diagnostic.get("primary_failure"):
                print(f"First failure ({diagnostic['operation']}): {diagnostic['primary_failure']}")
                if diagnostic.get("start_blocker"):
                    print(f"Start Array blocked by {diagnostic['start_blocker']}")
                attempt = diagnostic.get("last_imager_attempt")
                if attempt:
                    print(f"Last imager attempt ({diagnostic['imager_source']}): "
                          f"{attempt.get('request_id')} #{attempt.get('attempt_index')} "
                          f"{attempt.get('calibration_phase')} {attempt.get('reason')}")
                print(f"Last proven step: {diagnostic['last_proven_step'] or 'unknown'}, "
                      f"cleanup: {diagnostic['cleanup']}, rack hold: {diagnostic['rack_hold']}")
                if diagnostic.get("cleanup_failure"):
                    print(f"Cleanup failure: {diagnostic['cleanup_failure']}")
                print(diagnostic["intervention"])
            refusal = trial.get("observation", {}).get("last_rack_refusal")
            if refusal:
                print(f"Recent rack message: {refusal}")
            for stage in stages:
                print(f"{stage['role']} SAFE: {stage['status']}")
        else:
            print(f"Firmware {args.action}: {report['status'].upper()}")
        print(f"Final firmware role: {remote_result.get('final_firmware_role')}")
        print(f"Evidence: {report_path}")
        return 0 if report["status"] == "passed" else 2
    except (OSError, ValueError, FirmwareWorkflowError, workflow.WorkflowError,
            firmware_safe_hil.SafeHilValidationError) as exc:
        report["status"] = ("awaiting-pi-result" if (envelope or water96) and "observer_reply_error" in report
                            and isinstance(exc, FirmwareTransportError) else "failed")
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
