#!/usr/bin/env python3
"""Conservative Git updater for the LabCraft app.

This is the standalone backend for the app-update flow. Normal operator updates
avoid stash/reset/clean behavior so they either fast-forward cleanly or leave the
checkout untouched. Support-only rollback is isolated and uses a verified
``git reset --hard`` target only after dirty-worktree checks.
"""

from __future__ import annotations

import argparse
import ctypes
import errno
import hashlib
import json
import os
import platform
import re
import subprocess
import sys
import time
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Mapping, Sequence
from uuid import uuid4


STATUS_UPDATED = "updated"
STATUS_ALREADY_CURRENT = "already_current"
STATUS_NOT_GIT_REPO = "not_git_repo"
STATUS_DIRTY_WORKTREE = "dirty_worktree"
STATUS_WAIT_TIMEOUT = "wait_timeout"
STATUS_GIT_PULL_FAILED = "git_pull_failed"
STATUS_RELAUNCH_FAILED = "relaunch_failed"
STATUS_UPDATE_AVAILABLE = "update_available"
STATUS_UP_TO_DATE = "up_to_date"
STATUS_NO_UPSTREAM = "no_upstream"
STATUS_DIVERGED = "diverged"
STATUS_FETCH_FAILED = "fetch_failed"
STATUS_OFFLINE_BUNDLE_INVALID = "offline_bundle_invalid"
STATUS_OFFLINE_UPDATE_FAILED = "offline_update_failed"
STATUS_ROLLBACK_AVAILABLE = "rollback_available"
STATUS_ROLLBACK_NOT_CONFIGURED = "rollback_not_configured"
STATUS_ROLLED_BACK = "rolled_back"
STATUS_ROLLBACK_TARGET_INVALID = "rollback_target_invalid"
STATUS_ROLLBACK_FAILED = "rollback_failed"
STATUS_MACHINE_DATA_PROTECTION_FAILED = "machine_data_protection_failed"
STATUS_RECOVERY_REQUIRED = "recovery_required"
STATUS_LEGACY_SUPPORT_REQUIRED = "legacy_support_required"

OPERATION_UPDATE = "update"
OPERATION_ROLLBACK = "rollback"
UPDATE_SOURCE_ONLINE = "online"
UPDATE_SOURCE_OFFLINE = "offline"
RELEASE_CHANNEL_STABLE = "stable"
RELEASE_CHANNEL_RELEASE_CANDIDATE = "release_candidate"
RELEASE_CHANNELS = (RELEASE_CHANNEL_STABLE, RELEASE_CHANNEL_RELEASE_CANDIDATE)
OFFLINE_BUNDLE_SCHEMA_VERSION = "labcraft_update_bundle_v1"
OFFLINE_UPDATE_REF = "refs/labcraft/offline-update"
RELEASE_INDEX_SCHEMA_VERSION = "labcraft_release_index_v1"
RELEASE_MANIFEST_SCHEMA_VERSION_V1 = "labcraft_release_v1"
RELEASE_MANIFEST_SCHEMA_VERSION_V2 = "labcraft_release_v2"
RELEASE_MANIFEST_SCHEMA_VERSION = RELEASE_MANIFEST_SCHEMA_VERSION_V1
SUPPORTED_RELEASE_MANIFEST_SCHEMA_VERSIONS = frozenset(
    {RELEASE_MANIFEST_SCHEMA_VERSION_V1, RELEASE_MANIFEST_SCHEMA_VERSION_V2}
)
UPDATE_COMPATIBILITY_SCHEMA_VERSION = "labcraft_update_compatibility_v1"
RELEASE_INDEX_PATH = "releases/latest.json"
EXECUTION_DATA_COMPATIBILITY_PATH = "FreeRTOS-interface/execution_data_compatibility.json"
RELEASE_VERSION_RE = re.compile(r"v[0-9]+(?:\.[0-9]+){2}(?:-[A-Za-z0-9][A-Za-z0-9.-]*)?")
RELEASE_CANDIDATE_PREFIX_RE = re.compile(r"v[0-9]+(?:\.[0-9]+){2}-rc\.")
QT_ENV_VARS_TO_REMOVE_FOR_GUI = (
    "QT_QPA_PLATFORM_PLUGIN_PATH",
    "QT_QPA_FONTDIR",
    "QT_PLUGIN_PATH",
)
QT_PLATFORM_WAYLAND_PREFERENCE = "wayland;xcb"

EXIT_CODES = {
    STATUS_UPDATED: 0,
    STATUS_ALREADY_CURRENT: 0,
    STATUS_NOT_GIT_REPO: 2,
    STATUS_DIRTY_WORKTREE: 3,
    STATUS_WAIT_TIMEOUT: 4,
    STATUS_GIT_PULL_FAILED: 5,
    STATUS_RELAUNCH_FAILED: 6,
    STATUS_OFFLINE_BUNDLE_INVALID: 7,
    STATUS_OFFLINE_UPDATE_FAILED: 8,
    STATUS_ROLLED_BACK: 0,
    STATUS_ROLLBACK_TARGET_INVALID: 9,
    STATUS_ROLLBACK_FAILED: 10,
    STATUS_MACHINE_DATA_PROTECTION_FAILED: 11,
    STATUS_RECOVERY_REQUIRED: 12,
    STATUS_LEGACY_SUPPORT_REQUIRED: 13,
}

CHECK_EXIT_CODES = {
    STATUS_UPDATE_AVAILABLE: 0,
    STATUS_UP_TO_DATE: 0,
    STATUS_ROLLBACK_AVAILABLE: 0,
    STATUS_ROLLBACK_NOT_CONFIGURED: 0,
    STATUS_NOT_GIT_REPO: 2,
    STATUS_DIRTY_WORKTREE: 3,
    STATUS_NO_UPSTREAM: 7,
    STATUS_DIVERGED: 8,
    STATUS_FETCH_FAILED: 9,
    STATUS_OFFLINE_BUNDLE_INVALID: 10,
    STATUS_ROLLBACK_TARGET_INVALID: 11,
    STATUS_LEGACY_SUPPORT_REQUIRED: 12,
}

DEFAULT_APP_PATH = Path("FreeRTOS-interface") / "App.py"
DEFAULT_WAIT_TIMEOUT_S = 120.0
DEFAULT_GIT_TIMEOUT_S = 300.0
DEFAULT_DEFERRED_LAUNCH_WAIT_TIMEOUT_S = 30.0
DEFERRED_LAUNCH_ARG = "--deferred-launch"
OFFLINE_UPDATES_DIR_NAME = "LabCraftUpdates"
RC2_SOURCE_BINDING_RECOVERY_VERSION = "v1.3.0-rc.2"


@dataclass(frozen=True)
class CommandResult:
    args: tuple[str, ...]
    returncode: int
    stdout: str = ""
    stderr: str = ""


@dataclass(frozen=True)
class UpdateResult:
    status: str
    returncode: int
    message: str
    repo_root: Path | None
    branch: str = ""
    before_sha: str = ""
    after_sha: str = ""
    log_path: Path | None = None
    update_source: str = UPDATE_SOURCE_ONLINE
    offline_manifest_path: Path | None = None
    target_release_version: str = ""
    target_release_tag: str = ""
    target_release_sha: str = ""
    release_summary: str = ""
    release_notes: tuple[str, ...] = ()
    rollback_version: str = ""
    operation: str = OPERATION_UPDATE
    before_release_version: str = ""
    after_release_version: str = ""
    relaunch_authorized: bool = True
    safe_to_reopen_current: bool = True
    machine_data_update_id: str = ""
    machine_data_evidence_path: Path | None = None
    release_manifest_sha256: str = ""
    machine_data_contract: Mapping[str, object] | None = None
    requires_firmware: object = None


@dataclass(frozen=True)
class UpdateCheckResult:
    status: str
    returncode: int
    message: str
    repo_root: Path | None
    branch: str = ""
    upstream: str = ""
    head_sha: str = ""
    upstream_sha: str = ""
    ahead_count: int = 0
    behind_count: int = 0
    commits: tuple[str, ...] = ()
    log_path: Path | None = None
    update_source: str = UPDATE_SOURCE_ONLINE
    offline_manifest_path: Path | None = None
    offline_bundle_path: Path | None = None
    target_release_version: str = ""
    target_release_tag: str = ""
    target_release_sha: str = ""
    release_summary: str = ""
    release_notes: tuple[str, ...] = ()
    rollback_version: str = ""
    operation: str = OPERATION_UPDATE
    before_release_version: str = ""
    after_release_version: str = ""
    legacy_support_required: bool = False
    release_manifest_sha256: str = ""
    machine_data_contract: Mapping[str, object] | None = None
    requires_firmware: object = None


@dataclass(frozen=True)
class ProgressEvent:
    kind: str
    message: str
    details: str = ""
    command_result: CommandResult | None = None
    result: UpdateResult | None = None
    log_path: Path | None = None


@dataclass(frozen=True)
class UpdaterConfig:
    repo_root: Path = Path(".")
    wait_pid: int | None = None
    wait_timeout_s: float = DEFAULT_WAIT_TIMEOUT_S
    python_path: Path | None = None
    app_path: Path = DEFAULT_APP_PATH
    no_relaunch: bool = False
    relaunch_on_failure: bool = False
    gui: bool = False
    record_result: bool = False
    latest_result_path: Path | None = None
    git_timeout_s: float = DEFAULT_GIT_TIMEOUT_S
    log_path: Path | None = None
    platform_name: str | None = None
    offline_manifest_path: Path | None = None
    target_release: str | None = None
    release_channel: str = RELEASE_CHANNEL_STABLE
    rollback: bool = False
    machine_data_required: bool = False
    machine_data_root: Path | None = None
    machine_uuid: str = ""
    machine_id: str = ""
    activation_id: str = ""
    migration_id: str = ""
    active_pointer_sha256: str = ""
    source_app_version: str = ""
    source_commit: str = ""
    update_request_id: str = ""
    allow_legacy_rollback: bool = False
    support_operator: str = ""
    support_reason: str = ""
    support_reference: str = ""
    machine_id_confirmation: str = ""
    firmware_attestation: str = ""
    recover_rc2_source_binding: bool = False


CommandRunner = Callable[[Sequence[str], Path, float, Mapping[str, str] | None], CommandResult]
Launcher = Callable[[Sequence[str], Path], object]
Waiter = Callable[[int, float], bool]
ProgressCallback = Callable[[ProgressEvent], None]


@dataclass(frozen=True)
class OfflineBundleInfo:
    manifest_path: Path
    bundle_path: Path
    manifest: dict
    branch: str
    remote: str
    remote_url: str
    repo: str
    source_ref: str
    head_sha: str
    release_info: ReleaseTargetInfo | None = None
    merge_ref = ""


@dataclass(frozen=True)
class ReleaseTargetInfo:
    version: str
    tag: str
    sha: str
    summary: str = ""
    notes: tuple[str, ...] = ()
    rollback_version: str = ""
    release_manifest_sha256: str = ""
    machine_data_contract: Mapping[str, object] | None = None
    update_compatibility: Mapping[str, object] | None = None
    requires_firmware: object = None


class OfflineBundleError(RuntimeError):
    def __init__(self, message: str, *, command_result: CommandResult | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.command_result = command_result


class SourceBindingRecoveryError(RuntimeError):
    """The narrow rc.2 source-binding recovery preconditions were not met."""


class ReleaseMetadataError(RuntimeError):
    def __init__(self, message: str, *, command_result: CommandResult | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.command_result = command_result


class _LogBuffer:
    def __init__(self) -> None:
        self._lines: list[str] = []

    def add(self, message: str = "") -> None:
        stamp = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
        if message:
            self._lines.append(f"[{stamp}] {message}")
        else:
            self._lines.append("")

    def add_command(self, result: CommandResult) -> None:
        self.add(f"$ {' '.join(result.args)}")
        self.add(f"returncode: {result.returncode}")
        if result.stdout:
            self.add("stdout:")
            self._lines.extend(result.stdout.rstrip().splitlines())
        if result.stderr:
            self.add("stderr:")
            self._lines.extend(result.stderr.rstrip().splitlines())
        self.add()

    def write(self, path: Path) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("\n".join(self._lines).rstrip() + "\n", encoding="utf-8")
        return path


def _utc_file_stamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")


def default_log_path(repo_root: Path) -> Path:
    return repo_root / "local" / "update_logs" / f"update_{_utc_file_stamp()}.log"


def default_latest_result_path(repo_root: Path) -> Path:
    return repo_root / "local" / "update_logs" / "latest_update_result.json"


def sanitize_qt_environment_for_gui(env: dict[str, str] | None = None) -> dict[str, str]:
    target = os.environ if env is None else env
    removed = {}
    for name in QT_ENV_VARS_TO_REMOVE_FOR_GUI:
        if name in target:
            removed[name] = target.pop(name)
    prefer_qt_platform_for_gui(target)
    return removed


def prefer_qt_platform_for_gui(env: dict[str, str] | None = None) -> str:
    target = os.environ if env is None else env
    current_platform = str(target.get("QT_QPA_PLATFORM") or "").strip()
    wayland_display = str(target.get("WAYLAND_DISPLAY") or "").strip()
    if wayland_display and (not current_platform or current_platform.lower() == "xcb"):
        target["QT_QPA_PLATFORM"] = QT_PLATFORM_WAYLAND_PREFERENCE
        if current_platform:
            return (
                f"overrode QT_QPA_PLATFORM={current_platform} with {QT_PLATFORM_WAYLAND_PREFERENCE} "
                f"because WAYLAND_DISPLAY={wayland_display}"
            )
        return f"preferred QT_QPA_PLATFORM={QT_PLATFORM_WAYLAND_PREFERENCE} because WAYLAND_DISPLAY={wayland_display}"
    if current_platform:
        return f"preserved QT_QPA_PLATFORM={current_platform}"
    return "skipped Wayland preference because WAYLAND_DISPLAY is not set"


def _resolve_under_repo(repo_root: Path, value: Path | str) -> Path:
    path = Path(value)
    return path if path.is_absolute() else repo_root / path


def _is_windows(platform_name: str | None = None) -> bool:
    if platform_name is None:
        return os.name == "nt" or sys.platform.startswith("win")
    return platform_name.lower().startswith("win")


def resolve_python_path(
    repo_root: Path,
    explicit: Path | str | None = None,
    *,
    platform_name: str | None = None,
) -> Path:
    if explicit is not None:
        return _resolve_under_repo(repo_root, explicit)

    if _is_windows(platform_name):
        candidates = (
            Path("env") / "Scripts" / "python.exe",
            Path(".venv") / "Scripts" / "python.exe",
            Path("venv") / "Scripts" / "python.exe",
        )
    else:
        candidates = (
            Path("venv") / "bin" / "python",
            Path(".venv") / "bin" / "python",
            Path("env") / "bin" / "python",
        )

    for rel_path in candidates:
        candidate = repo_root / rel_path
        if candidate.is_file():
            return candidate

    return Path(sys.executable)


def default_command_runner(
    args: Sequence[str],
    cwd: Path,
    timeout_s: float,
    env_updates: Mapping[str, str] | None = None,
) -> CommandResult:
    env = os.environ.copy()
    if env_updates:
        env.update(env_updates)

    str_args = tuple(str(arg) for arg in args)
    try:
        completed = subprocess.run(
            list(str_args),
            cwd=str(cwd),
            env=env,
            shell=False,
            capture_output=True,
            text=True,
            check=False,
            timeout=max(0.0, float(timeout_s)),
        )
        return CommandResult(
            args=str_args,
            returncode=int(completed.returncode),
            stdout=completed.stdout or "",
            stderr=completed.stderr or "",
        )
    except FileNotFoundError as exc:
        return CommandResult(args=str_args, returncode=127, stderr=str(exc))
    except subprocess.TimeoutExpired as exc:
        stdout = exc.stdout.decode(errors="replace") if isinstance(exc.stdout, bytes) else (exc.stdout or "")
        stderr = exc.stderr.decode(errors="replace") if isinstance(exc.stderr, bytes) else (exc.stderr or "")
        timeout_msg = f"Command timed out after {timeout_s:.1f} seconds."
        return CommandResult(args=str_args, returncode=124, stdout=stdout, stderr=(stderr + "\n" + timeout_msg).strip())


def _run_git(
    repo_root: Path,
    git_args: Sequence[str],
    timeout_s: float,
    command_runner: CommandRunner,
) -> CommandResult:
    return command_runner(
        ["git", *git_args],
        repo_root,
        timeout_s,
        {"GIT_TERMINAL_PROMPT": "0"},
    )


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _repo_slug_from_remote_url(remote_url: str) -> str:
    text = str(remote_url or "").strip()
    if not text:
        return ""

    match = re.search(r"github\.com[:/](?P<owner>[^/\s:]+)/(?P<repo>[^/\s]+?)(?:\.git)?/?$", text)
    if match:
        return f"{match.group('owner')}/{match.group('repo')}"

    path_text = text.replace("\\", "/").rstrip("/")
    name = path_text.rsplit("/", 1)[-1]
    if name.endswith(".git"):
        name = name[:-4]
    return name


def _record_or_log_command(
    log: _LogBuffer,
    result: CommandResult,
    progress_callback: ProgressCallback | None,
) -> None:
    if progress_callback is None:
        log.add_command(result)
    else:
        _record_command(log, result, progress_callback)


def _run_git_with_log(
    repo_root: Path,
    git_args: Sequence[str],
    config: UpdaterConfig,
    command_runner: CommandRunner,
    log: _LogBuffer,
    progress_callback: ProgressCallback | None = None,
) -> CommandResult:
    result = _run_git(repo_root, git_args, config.git_timeout_s, command_runner)
    _record_or_log_command(log, result, progress_callback)
    return result


def _normalize_release_version(value: object, *, context: str = "release version") -> str:
    if not isinstance(value, str):
        raise ReleaseMetadataError(f"{context} must be a string.")
    version = value.strip()
    if not version:
        raise ReleaseMetadataError(f"{context} is empty.")
    if "/" in version or "\\" in version or ".." in version or not RELEASE_VERSION_RE.fullmatch(version):
        raise ReleaseMetadataError(f"{context} is not a supported LabCraft version: {version}")
    return version


def _normalize_release_candidate_prefix(value: object, *, context: str = "release candidate tag_prefix") -> str:
    if not isinstance(value, str):
        raise ReleaseMetadataError(f"{context} must be a string.")
    prefix = value.strip()
    if not prefix:
        raise ReleaseMetadataError(f"{context} is empty.")
    if "/" in prefix or "\\" in prefix or ".." in prefix or not RELEASE_CANDIDATE_PREFIX_RE.fullmatch(prefix):
        raise ReleaseMetadataError(f"{context} is not a supported LabCraft release-candidate prefix: {prefix}")
    return prefix


def _release_candidate_number(version: str, *, prefix: str) -> int | None:
    if not version.startswith(prefix):
        return None
    suffix = version[len(prefix) :]
    if not suffix.isdigit():
        return None
    number = int(suffix)
    return number if number > 0 else None


def _load_git_json(
    repo_root: Path,
    *,
    ref: str,
    path: str,
    config: UpdaterConfig,
    command_runner: CommandRunner,
    log: _LogBuffer,
    progress_callback: ProgressCallback | None = None,
) -> dict:
    result = _run_git_with_log(
        repo_root,
        ["show", f"{ref}:{path}"],
        config,
        command_runner,
        log,
        progress_callback,
    )
    if result.returncode != 0:
        raise ReleaseMetadataError(f"Release metadata could not be read from {ref}:{path}.", command_result=result)
    try:
        payload = json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        raise ReleaseMetadataError(f"Release metadata at {ref}:{path} is not valid JSON: {exc}") from exc
    if not isinstance(payload, dict):
        raise ReleaseMetadataError(f"Release metadata at {ref}:{path} must contain a JSON object.")
    return payload


def _release_notes_from_manifest(manifest: dict) -> tuple[str, ...]:
    raw_notes = manifest.get("notes", [])
    if raw_notes is None:
        return ()
    if not isinstance(raw_notes, list):
        raise ReleaseMetadataError("Release manifest notes must be a list.")
    return tuple(str(note).strip() for note in raw_notes if str(note).strip())


def _rollback_version_from_manifest(manifest: dict) -> str:
    rollback = manifest.get("rollback_version")
    if rollback in (None, ""):
        return ""
    return _normalize_release_version(rollback, context="release manifest rollback_version")


def _normalize_release_channel(channel: str | None) -> str:
    selected = str(channel or RELEASE_CHANNEL_STABLE).strip()
    if selected not in RELEASE_CHANNELS:
        raise ReleaseMetadataError(f"Release channel {selected!r} is not supported.")
    return selected


def _release_channel_label(channel: str | None) -> str:
    selected = str(channel or RELEASE_CHANNEL_STABLE).strip()
    if selected == RELEASE_CHANNEL_RELEASE_CANDIDATE:
        return "release candidate"
    return "stable"


def _validate_update_compatibility(value: object) -> Mapping[str, object] | None:
    if value in (None, ""):
        return None
    if not isinstance(value, dict):
        raise ReleaseMetadataError("Release manifest update_compatibility must be an object.")
    expected = {"schema_version", "direct_legacy_sources"}
    if set(value) != expected:
        raise ReleaseMetadataError("Release manifest update_compatibility fields are invalid.")
    if value.get("schema_version") != UPDATE_COMPATIBILITY_SCHEMA_VERSION:
        raise ReleaseMetadataError(
            "Release manifest update_compatibility schema_version is unsupported."
        )
    raw_sources = value.get("direct_legacy_sources")
    if not isinstance(raw_sources, list) or not raw_sources:
        raise ReleaseMetadataError(
            "Release manifest direct_legacy_sources must be a nonempty list."
        )
    sources: list[str] = []
    for raw_source in raw_sources:
        try:
            source = _normalize_release_version(
                raw_source,
                context="release manifest direct legacy source",
            )
        except ReleaseMetadataError as exc:
            raise ReleaseMetadataError(exc.message) from exc
        if source != raw_source:
            raise ReleaseMetadataError(
                "Release manifest direct legacy source versions cannot contain surrounding whitespace."
            )
        if source in sources:
            raise ReleaseMetadataError(
                f"Release manifest direct_legacy_sources lists {source} more than once."
            )
        sources.append(source)
    return {
        "schema_version": UPDATE_COMPATIBILITY_SCHEMA_VERSION,
        "direct_legacy_sources": tuple(sources),
    }


def _validate_release_manifest(
    manifest: dict,
    *,
    expected_version: str,
    expected_channel: str | None = None,
) -> ReleaseTargetInfo:
    schema_version = manifest.get("schema_version")
    if schema_version not in SUPPORTED_RELEASE_MANIFEST_SCHEMA_VERSIONS:
        raise ReleaseMetadataError("Release manifest has an unsupported schema_version.")
    version = _normalize_release_version(manifest.get("version"), context="release manifest version")
    tag = _normalize_release_version(manifest.get("tag"), context="release manifest tag")
    if version != expected_version:
        raise ReleaseMetadataError("Release manifest version does not match the selected release.")
    if tag != expected_version:
        raise ReleaseMetadataError("Release manifest tag does not match the selected release.")
    channel = str(manifest.get("channel") or "").strip()
    if channel and channel not in RELEASE_CHANNELS:
        raise ReleaseMetadataError("Release manifest channel must be stable or release_candidate.")
    if expected_channel is not None and channel != expected_channel:
        raise ReleaseMetadataError(f"Release manifest channel must be {expected_channel}.")
    if schema_version == RELEASE_MANIFEST_SCHEMA_VERSION_V2 and channel != RELEASE_CHANNEL_RELEASE_CANDIDATE:
        raise ReleaseMetadataError(
            "Release manifest schema v2 is reserved for release_candidate updates."
        )
    machine_data_contract = manifest.get("machine_data")
    if machine_data_contract is not None:
        if not isinstance(machine_data_contract, dict):
            raise ReleaseMetadataError("Release manifest machine_data must be an object.")
        expected_machine_data_keys = {
            "preservation_contract",
            "data_schema_version",
            "transition",
            "transition_id",
        }
        if set(machine_data_contract) != expected_machine_data_keys:
            raise ReleaseMetadataError("Release manifest machine_data fields are invalid.")
        if machine_data_contract.get("preservation_contract") != "labcraft.machine_data_update.v1":
            raise ReleaseMetadataError("Release manifest preservation_contract is unsupported.")
        data_schema_version = machine_data_contract.get("data_schema_version")
        if type(data_schema_version) is not int or data_schema_version <= 0:
            raise ReleaseMetadataError("Release manifest data_schema_version must be a positive integer.")
        transition = machine_data_contract.get("transition")
        transition_id = machine_data_contract.get("transition_id")
        if transition == "none":
            if transition_id is not None:
                raise ReleaseMetadataError("Release manifest transition_id must be null for transition none.")
        elif transition == "bootstrap_recovery":
            if not isinstance(transition_id, str) or not transition_id.strip():
                raise ReleaseMetadataError("Release manifest bootstrap_recovery requires transition_id.")
        else:
            raise ReleaseMetadataError("Release manifest machine-data transition is unsupported.")
        machine_data_contract = dict(machine_data_contract)
    update_compatibility = _validate_update_compatibility(
        manifest.get("update_compatibility")
    )
    manifest_sha = hashlib.sha256(
        json.dumps(
            manifest,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
            allow_nan=False,
        ).encode("utf-8")
    ).hexdigest()
    return ReleaseTargetInfo(
        version=version,
        tag=tag,
        sha="",
        summary=str(manifest.get("summary") or "").strip(),
        notes=_release_notes_from_manifest(manifest),
        rollback_version=_rollback_version_from_manifest(manifest),
        release_manifest_sha256=manifest_sha,
        machine_data_contract=machine_data_contract,
        update_compatibility=update_compatibility,
        requires_firmware=manifest.get("requires_firmware"),
    )


def _parse_execution_data_compatibility(payload: object) -> tuple[set[str], set[str]]:
    fields = {"schema_name", "schema_version", "capabilities", "required_capabilities"}
    if (not isinstance(payload, dict) or set(payload) != fields
            or payload.get("schema_name") != "labcraft.execution_data_compatibility"
            or type(payload.get("schema_version")) is not int or payload["schema_version"] != 1):
        raise ValueError("invalid execution-data compatibility declaration")
    sets = []
    for field in ("capabilities", "required_capabilities"):
        values = payload[field]
        if (not isinstance(values, list) or not values
                or any(not isinstance(v, str) or not re.fullmatch(r"[a-z][a-z0-9_]*", v) for v in values)
                or len(set(values)) != len(values)):
            raise ValueError(f"invalid {field}")
        sets.append(set(values))
    if not sets[1] <= sets[0]:
        raise ValueError("required capabilities exceed supported capabilities")
    return sets[0], sets[1]


def _validate_execution_data_target(
    repo_root: Path, target: ReleaseTargetInfo | None, *, config: UpdaterConfig,
    command_runner: CommandRunner, log: _LogBuffer,
    progress_callback: ProgressCallback | None = None,
) -> bool:
    """Keep the execution-data floor across installs, including chained rollback.

    Experiments may live outside the machine store or on removable media. A scan
    cannot prove an older reader safe. Releases predating this declaration retain
    their existing update behavior; declaring releases require the floor even
    before the first experiment is saved. Never execute code from the target.
    """
    path = repo_root / EXECUTION_DATA_COMPATIBILITY_PATH
    recovery = (
        "This installation requires version-4 execution calibration support, "
        "volume-bounded allocation, version-2 calibration history and dispense results, "
        "version-3 reviewed dispenses and partial-well calibration history, "
        "and version-4 unresolved dispense observations. "
        "Keep using the current version, or choose a "
        "qualified release/bundle with those capabilities. If the app has closed, "
        "use Reopen Current Version. Experiment files must not be downgraded."
    )
    try:
        if path.is_symlink():
            raise ValueError("source compatibility declaration is a symbolic link")
        try:
            source_text = path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return False
        _, required = _parse_execution_data_compatibility(json.loads(source_text))
        if target is None or not re.fullmatch(r"[0-9a-fA-F]{40}", target.sha):
            raise ValueError("target has no exact release commit")
        payload = _load_git_json(
            repo_root, ref=target.sha, path=EXECUTION_DATA_COMPATIBILITY_PATH,
            config=config, command_runner=command_runner, log=log,
            progress_callback=progress_callback,
        )
        supported, target_floor = _parse_execution_data_compatibility(payload)
        if not required <= supported or not required <= target_floor:
            raise ValueError("target does not preserve the required execution-data capabilities")
    except (OSError, ValueError, ReleaseMetadataError) as exc:
        raise ReleaseMetadataError(f"Execution-data compatibility check failed: {exc}. {recovery}") from exc
    log.add(f"execution_data_compatibility: {target.sha} preserves {', '.join(sorted(required))}")
    return True


def _resolve_release_tag(
    repo_root: Path,
    *,
    version: str,
    config: UpdaterConfig,
    command_runner: CommandRunner,
    log: _LogBuffer,
    progress_callback: ProgressCallback | None = None,
    expected_channel: str | None = None,
) -> ReleaseTargetInfo:
    tag = version
    tag_result = _run_git_with_log(
        repo_root,
        ["rev-parse", f"{tag}^{{commit}}"],
        config,
        command_runner,
        log,
        progress_callback,
    )
    sha = tag_result.stdout.strip()
    if tag_result.returncode != 0 or not sha:
        raise ReleaseMetadataError(f"Release tag {tag} could not be resolved to a commit.", command_result=tag_result)

    manifest = _load_git_json(
        repo_root,
        ref=sha if (repo_root / EXECUTION_DATA_COMPATIBILITY_PATH).exists() else tag,
        path=f"releases/{version}.json",
        config=config,
        command_runner=command_runner,
        log=log,
        progress_callback=progress_callback,
    )
    info = _validate_release_manifest(manifest, expected_version=version, expected_channel=expected_channel)
    info = replace(info, sha=sha)
    _validate_execution_data_target(
        repo_root, info, config=config, command_runner=command_runner, log=log,
        progress_callback=progress_callback,
    )
    return info


def _release_candidate_series_from_index(index: dict) -> tuple[str, str, int] | None:
    raw_series = index.get("release_candidate_series")
    if raw_series in (None, ""):
        return None
    if not isinstance(raw_series, dict):
        raise ReleaseMetadataError("Release index release_candidate_series must be an object.")
    prefix = _normalize_release_candidate_prefix(raw_series.get("tag_prefix"))
    minimum = _normalize_release_version(raw_series.get("minimum"), context="release_candidate_series minimum")
    minimum_number = _release_candidate_number(minimum, prefix=prefix)
    if minimum_number is None:
        raise ReleaseMetadataError("Release index release_candidate_series minimum must match tag_prefix.")
    return prefix, minimum, minimum_number


def _resolve_release_candidate_series_target(
    repo_root: Path,
    *,
    index: dict,
    config: UpdaterConfig,
    command_runner: CommandRunner,
    log: _LogBuffer,
    progress_callback: ProgressCallback | None = None,
) -> ReleaseTargetInfo | None:
    series = _release_candidate_series_from_index(index)
    if series is None:
        return None
    prefix, _minimum, minimum_number = series
    tag_result = _run_git_with_log(
        repo_root,
        ["tag", "--list", f"{prefix}*"],
        config,
        command_runner,
        log,
        progress_callback,
    )
    if tag_result.returncode != 0:
        log.add("release_candidate_series: git tag --list failed; falling back to exact release_candidate pointer.")
        return None

    candidates: list[tuple[int, str]] = []
    for line in _split_commit_lines(tag_result.stdout):
        number = _release_candidate_number(line, prefix=prefix)
        if number is not None and number >= minimum_number:
            candidates.append((number, line))

    for _number, version in sorted(set(candidates), reverse=True):
        try:
            return _resolve_release_tag(
                repo_root,
                version=version,
                config=config,
                command_runner=command_runner,
                log=log,
                progress_callback=progress_callback,
                expected_channel=RELEASE_CHANNEL_RELEASE_CANDIDATE,
            )
        except ReleaseMetadataError as exc:
            log.add(f"release_candidate_series: skipped {version}: {exc.message}")
            continue
    return None


def _resolve_release_target(
    repo_root: Path,
    *,
    upstream: str,
    config: UpdaterConfig,
    command_runner: CommandRunner,
    log: _LogBuffer,
    progress_callback: ProgressCallback | None = None,
    target_release: str | None = None,
) -> ReleaseTargetInfo:
    if target_release:
        version = _normalize_release_version(target_release, context="target release")
        return _resolve_release_tag(
            repo_root,
            version=version,
            config=config,
            command_runner=command_runner,
            log=log,
            progress_callback=progress_callback,
        )

    index = _load_git_json(
        repo_root,
        ref=upstream,
        path=RELEASE_INDEX_PATH,
        config=config,
        command_runner=command_runner,
        log=log,
        progress_callback=progress_callback,
    )
    if index.get("schema_version") != RELEASE_INDEX_SCHEMA_VERSION:
        raise ReleaseMetadataError("Release index has an unsupported schema_version.")
    channel = _normalize_release_channel(config.release_channel)
    if channel == RELEASE_CHANNEL_RELEASE_CANDIDATE:
        series_target = _resolve_release_candidate_series_target(
            repo_root,
            index=index,
            config=config,
            command_runner=command_runner,
            log=log,
            progress_callback=progress_callback,
        )
        if series_target is not None:
            return series_target

    raw_version = index.get(channel)
    if raw_version in (None, ""):
        raise ReleaseMetadataError(f"Release index does not define a {channel} version.")
    version = _normalize_release_version(raw_version, context=f"release index {channel} version")
    return _resolve_release_tag(
        repo_root,
        version=version,
        config=config,
        command_runner=command_runner,
        log=log,
        progress_callback=progress_callback,
        expected_channel=channel,
    )


def _read_worktree_release_version(repo_root: Path) -> str:
    version_path = repo_root / "VERSION"
    try:
        text = version_path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ReleaseMetadataError(f"Current release VERSION could not be read: {exc}") from exc
    return _normalize_release_version(text.strip(), context="current release VERSION")


def _release_fields(info: ReleaseTargetInfo | None) -> dict:
    if info is None:
        return {}
    return {
        "target_release_version": info.version,
        "target_release_tag": info.tag,
        "target_release_sha": info.sha,
        "release_summary": info.summary,
        "release_notes": info.notes,
        "rollback_version": info.rollback_version,
        "release_manifest_sha256": info.release_manifest_sha256,
        "machine_data_contract": info.machine_data_contract,
        "requires_firmware": info.requires_firmware,
    }


def _offline_update_target_ref() -> str:
    return f"{OFFLINE_UPDATE_REF}^{{commit}}"


def _offline_release_info_from_manifest(manifest: dict, *, head_sha: str) -> ReleaseTargetInfo | None:
    release_keys = ("release_version", "release_tag", "release_manifest", "rollback_version")
    if not any(manifest.get(key) not in (None, "") for key in release_keys):
        return None

    release_version = manifest.get("release_version")
    release_tag = manifest.get("release_tag")
    release_manifest = manifest.get("release_manifest")
    if release_version in (None, "") or release_tag in (None, "") or release_manifest in (None, ""):
        raise OfflineBundleError("Offline update release manifest is missing release_version, release_tag, or release_manifest.")
    if not isinstance(release_manifest, dict):
        raise OfflineBundleError("Offline update release_manifest must be a JSON object.")

    try:
        version = _normalize_release_version(release_version, context="offline release_version")
        tag = _normalize_release_version(release_tag, context="offline release_tag")
        info = _validate_release_manifest(release_manifest, expected_version=version)
    except ReleaseMetadataError as exc:
        raise OfflineBundleError(str(exc.message)) from exc

    if info.tag != tag:
        raise OfflineBundleError("Offline update release_tag does not match release_manifest tag.")

    rollback = manifest.get("rollback_version")
    rollback_version = info.rollback_version
    if rollback not in (None, ""):
        try:
            manifest_rollback = _normalize_release_version(rollback, context="offline rollback_version")
        except ReleaseMetadataError as exc:
            raise OfflineBundleError(str(exc.message)) from exc
        if rollback_version and manifest_rollback != rollback_version:
            raise OfflineBundleError("Offline update rollback_version does not match release_manifest rollback_version.")
        rollback_version = manifest_rollback

    return replace(info, tag=tag, sha=head_sha, rollback_version=rollback_version)


def _resolve_offline_manifest_path(repo_root: Path, manifest_path: Path | str) -> Path:
    path = Path(manifest_path)
    return (path if path.is_absolute() else repo_root / path).resolve()


def _resolve_manifest_bundle_path(manifest_path: Path, bundle_filename: object) -> Path:
    if not isinstance(bundle_filename, str) or not bundle_filename.strip():
        raise OfflineBundleError("Offline update manifest is missing bundle_filename.")

    bundle_name = Path(bundle_filename)
    if bundle_name.is_absolute() or "/" in bundle_filename or "\\" in bundle_filename or bundle_name.name != bundle_filename:
        raise OfflineBundleError("Offline update manifest bundle_filename must be a filename next to the manifest.")

    return (manifest_path.parent / bundle_name).resolve()


def _load_offline_manifest(manifest_path: Path) -> dict:
    if not manifest_path.is_file():
        raise OfflineBundleError(f"Offline update manifest was not found: {manifest_path}")
    try:
        payload = json.loads(manifest_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise OfflineBundleError(f"Offline update manifest is not valid JSON: {exc}") from exc
    except OSError as exc:
        raise OfflineBundleError(f"Offline update manifest could not be read: {exc}") from exc
    if not isinstance(payload, dict):
        raise OfflineBundleError("Offline update manifest must contain a JSON object.")
    return payload


def _validate_offline_bundle(
    repo_root: Path,
    *,
    manifest_path: Path | str,
    branch: str,
    config: UpdaterConfig,
    log: _LogBuffer,
    command_runner: CommandRunner,
    progress_callback: ProgressCallback | None = None,
) -> OfflineBundleInfo:
    resolved_manifest_path = _resolve_offline_manifest_path(repo_root, manifest_path)
    log.add(f"offline_manifest_path: {resolved_manifest_path}")
    manifest = _load_offline_manifest(resolved_manifest_path)

    schema_version = str(manifest.get("schema_version", "") or "")
    if schema_version != OFFLINE_BUNDLE_SCHEMA_VERSION:
        raise OfflineBundleError("Offline update manifest has an unsupported schema version.")

    manifest_branch = str(manifest.get("branch", "") or "")
    if not branch:
        raise OfflineBundleError("Offline update cannot continue because the current branch could not be resolved.")
    if manifest_branch != branch:
        raise OfflineBundleError(
            f"Offline update bundle is for branch {manifest_branch!r}, but this checkout is on {branch!r}."
        )

    remote = str(manifest.get("remote", "") or "")
    if not remote:
        raise OfflineBundleError("Offline update manifest is missing remote.")

    repo = str(manifest.get("repo", "") or "")
    if not repo:
        raise OfflineBundleError("Offline update manifest is missing repo.")

    remote_url = str(manifest.get("remote_url", "") or "")
    manifest_remote_slug = _repo_slug_from_remote_url(remote_url)
    if manifest_remote_slug and manifest_remote_slug != repo:
        raise OfflineBundleError("Offline update manifest repo does not match its remote_url.")

    remote_url_result = _run_git(
        repo_root,
        ["config", "--get", f"remote.{remote}.url"],
        config.git_timeout_s,
        command_runner,
    )
    _record_or_log_command(log, remote_url_result, progress_callback)
    if remote_url_result.returncode != 0 or not remote_url_result.stdout.strip():
        raise OfflineBundleError(
            f"Offline update cannot resolve local remote URL for {remote!r}.",
            command_result=remote_url_result,
        )
    local_remote_url = remote_url_result.stdout.strip()
    local_repo_slug = _repo_slug_from_remote_url(local_remote_url)
    if local_repo_slug != repo:
        raise OfflineBundleError(
            f"Offline update bundle is for repo {repo!r}, but this checkout remote is {local_repo_slug!r}."
        )

    release_fields_present = any(
        manifest.get(key) not in (None, "")
        for key in ("release_version", "release_tag", "release_manifest", "rollback_version")
    )
    source_ref = str(manifest.get("source_ref", "") or "")
    if release_fields_present:
        try:
            release_tag = _normalize_release_version(manifest.get("release_tag"), context="offline release_tag")
        except ReleaseMetadataError as exc:
            raise OfflineBundleError(str(exc.message)) from exc
        expected_source_ref = f"refs/tags/{release_tag}"
    else:
        expected_source_ref = f"refs/remotes/{remote}/{manifest_branch}"
    if source_ref != expected_source_ref:
        raise OfflineBundleError("Offline update manifest source_ref does not match its update target metadata.")

    head_sha = str(manifest.get("head_sha", "") or "")
    if not re.fullmatch(r"[0-9a-fA-F]{40,64}", head_sha):
        raise OfflineBundleError("Offline update manifest has an invalid head_sha.")
    release_info = _offline_release_info_from_manifest(manifest, head_sha=head_sha)

    bundle_path = _resolve_manifest_bundle_path(resolved_manifest_path, manifest.get("bundle_filename"))
    if not bundle_path.is_file():
        raise OfflineBundleError(f"Offline update bundle was not found: {bundle_path}")

    expected_sha256 = str(manifest.get("bundle_sha256", "") or "").lower()
    actual_sha256 = _sha256_file(bundle_path).lower()
    if not expected_sha256 or actual_sha256 != expected_sha256:
        raise OfflineBundleError("Offline update bundle SHA256 does not match the manifest.")

    verify_result = _run_git(
        repo_root,
        ["bundle", "verify", str(bundle_path)],
        config.git_timeout_s,
        command_runner,
    )
    _record_or_log_command(log, verify_result, progress_callback)
    if verify_result.returncode != 0:
        raise OfflineBundleError(
            "Git could not verify the offline update bundle.",
            command_result=verify_result,
        )

    return OfflineBundleInfo(
        manifest_path=resolved_manifest_path,
        bundle_path=bundle_path,
        manifest=manifest,
        branch=manifest_branch,
        remote=remote,
        remote_url=remote_url,
        repo=repo,
        source_ref=source_ref,
        head_sha=head_sha,
        release_info=release_info,
    )


def _prepare_offline_update_ref(
    repo_root: Path,
    *,
    manifest_path: Path | str,
    branch: str,
    config: UpdaterConfig,
    log: _LogBuffer,
    command_runner: CommandRunner,
    progress_callback: ProgressCallback | None = None,
) -> OfflineBundleInfo:
    info = _validate_offline_bundle(
        repo_root,
        manifest_path=manifest_path,
        branch=branch,
        config=config,
        log=log,
        command_runner=command_runner,
        progress_callback=progress_callback,
    )
    fetch_result = _run_git(
        repo_root,
        ["fetch", "--force", str(info.bundle_path), f"{info.source_ref}:{OFFLINE_UPDATE_REF}"],
        config.git_timeout_s,
        command_runner,
    )
    _record_or_log_command(log, fetch_result, progress_callback)
    if fetch_result.returncode != 0:
        raise OfflineBundleError(
            "Git could not fetch the offline update bundle.",
            command_result=fetch_result,
        )

    ref_result = _run_git(repo_root, ["rev-parse", _offline_update_target_ref()], config.git_timeout_s, command_runner)
    _record_or_log_command(log, ref_result, progress_callback)
    if ref_result.returncode != 0 or not ref_result.stdout.strip():
        raise OfflineBundleError(
            "Git could not resolve the fetched offline update ref.",
            command_result=ref_result,
        )
    fetched_sha = ref_result.stdout.strip()
    if fetched_sha.lower() != info.head_sha.lower():
        raise OfflineBundleError("Fetched offline update ref does not match the manifest head_sha.")

    try:
        _validate_execution_data_target(
            repo_root, info.release_info, config=config, command_runner=command_runner,
            log=log, progress_callback=progress_callback,
        )
    except ReleaseMetadataError as exc:
        raise OfflineBundleError(exc.message) from exc
    return info


def _dedupe_paths(paths: Sequence[Path]) -> tuple[Path, ...]:
    seen: set[str] = set()
    result: list[Path] = []
    for path in paths:
        resolved = Path(path).resolve()
        key = str(resolved).lower() if _is_windows() else str(resolved)
        if key in seen:
            continue
        seen.add(key)
        result.append(resolved)
    return tuple(result)


def _psutil_removable_roots(*, platform_name: str | None = None) -> tuple[Path, ...]:
    try:
        import psutil
    except Exception:
        return ()

    roots: list[Path] = []
    try:
        partitions = psutil.disk_partitions(all=False)
    except Exception:
        return ()

    is_windows = _is_windows(platform_name)
    for partition in partitions:
        mountpoint = getattr(partition, "mountpoint", "") or ""
        if not mountpoint:
            continue
        opts = {part.strip().lower() for part in str(getattr(partition, "opts", "") or "").split(",")}
        if is_windows:
            if "removable" in opts or "cdrom" in opts:
                roots.append(Path(mountpoint))
        elif "removable" in opts or "cdrom" in opts:
            roots.append(Path(mountpoint))
    return _dedupe_paths(roots)


def _default_offline_search_roots(*, platform_name: str | None = None) -> tuple[Path, ...]:
    roots = list(_psutil_removable_roots(platform_name=platform_name))
    if _is_windows(platform_name):
        if not roots:
            for code in range(ord("A"), ord("Z") + 1):
                root = Path(f"{chr(code)}:\\")
                if root.exists():
                    roots.append(root)
    else:
        for root in (Path("/media"), Path("/run/media"), Path("/mnt"), Path("/Volumes")):
            if root.exists():
                roots.append(root)
    return _dedupe_paths(roots)


def _iter_labcraft_update_dirs(root: Path) -> tuple[Path, ...]:
    root = Path(root)
    candidates: list[Path] = []
    if root.name == OFFLINE_UPDATES_DIR_NAME:
        candidates.append(root)
    candidates.append(root / OFFLINE_UPDATES_DIR_NAME)

    try:
        children = [child for child in root.iterdir() if child.is_dir()]
    except OSError:
        children = []
    for child in children:
        if child.name == OFFLINE_UPDATES_DIR_NAME:
            candidates.append(child)
        candidates.append(child / OFFLINE_UPDATES_DIR_NAME)
        try:
            grandchildren = [grandchild for grandchild in child.iterdir() if grandchild.is_dir()]
        except OSError:
            grandchildren = []
        for grandchild in grandchildren:
            if grandchild.name == OFFLINE_UPDATES_DIR_NAME:
                candidates.append(grandchild)
            candidates.append(grandchild / OFFLINE_UPDATES_DIR_NAME)

    return _dedupe_paths([candidate for candidate in candidates if candidate.is_dir()])


def find_offline_update_manifests(search_roots: Sequence[Path | str] | None = None) -> tuple[Path, ...]:
    roots = (
        tuple(Path(root) for root in search_roots)
        if search_roots is not None
        else _default_offline_search_roots()
    )
    manifests: list[Path] = []
    for root in roots:
        for updates_dir in _iter_labcraft_update_dirs(Path(root)):
            try:
                manifests.extend(path for path in updates_dir.glob("*.json") if path.is_file())
            except OSError:
                continue
    return _dedupe_paths(sorted(manifests, key=lambda path: str(path)))


def _offline_manifest_sort_timestamp(path: Path) -> float:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        created_at = str(payload.get("created_at_utc") or "")
        if created_at:
            return datetime.fromisoformat(created_at.replace("Z", "+00:00")).timestamp()
    except Exception:
        pass
    try:
        return path.stat().st_mtime
    except OSError:
        return 0.0


def _sort_offline_manifest_candidates(manifest_paths: Sequence[Path | str]) -> tuple[Path, ...]:
    paths = _dedupe_paths([Path(path) for path in manifest_paths])
    return tuple(
        sorted(
            paths,
            key=lambda path: (_offline_manifest_sort_timestamp(path), str(path)),
            reverse=True,
        )
    )


def _process_exists_posix(pid: int) -> bool:
    try:
        os.kill(int(pid), 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError as exc:
        if exc.errno == errno.ESRCH:
            return False
        return True
    return True


def _wait_for_process_exit_windows(pid: int, timeout_s: float) -> bool:
    try:
        kernel32 = ctypes.windll.kernel32
    except AttributeError:
        return _wait_for_process_exit_by_polling(pid, timeout_s)

    try:
        from ctypes import wintypes

        kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel32.OpenProcess.restype = wintypes.HANDLE
        kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        kernel32.WaitForSingleObject.restype = wintypes.DWORD
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel32.CloseHandle.restype = wintypes.BOOL
    except Exception:
        pass

    synchronize = 0x00100000
    process_query_limited_information = 0x1000
    wait_object_0 = 0x00000000
    wait_timeout = 0x00000102
    wait_failed = 0xFFFFFFFF
    error_invalid_parameter = 87

    handle = kernel32.OpenProcess(
        synchronize | process_query_limited_information,
        False,
        int(pid),
    )
    if not handle:
        err = int(kernel32.GetLastError())
        return err == error_invalid_parameter

    try:
        timeout_ms = max(0, int(float(timeout_s) * 1000))
        result = int(kernel32.WaitForSingleObject(handle, timeout_ms))
        if result == wait_object_0:
            return True
        if result == wait_timeout:
            return False
        if result == wait_failed:
            return _wait_for_process_exit_by_polling(pid, timeout_s)
        return False
    finally:
        kernel32.CloseHandle(handle)


def _wait_for_process_exit_by_polling(
    pid: int,
    timeout_s: float,
    *,
    process_exists: Callable[[int], bool] = _process_exists_posix,
    sleep: Callable[[float], None] = time.sleep,
    poll_s: float = 0.25,
) -> bool:
    deadline = time.monotonic() + max(0.0, float(timeout_s))
    while time.monotonic() <= deadline:
        if not process_exists(int(pid)):
            return True
        sleep(max(0.01, float(poll_s)))
    return not process_exists(int(pid))


def wait_for_process_exit(pid: int, timeout_s: float, *, platform_name: str | None = None) -> bool:
    if _is_windows(platform_name):
        return _wait_for_process_exit_windows(pid, timeout_s)
    return _wait_for_process_exit_by_polling(pid, timeout_s)


def detached_process_launcher(command: Sequence[str], cwd: Path) -> object:
    str_command = [str(part) for part in command]
    base_kwargs = {
        "cwd": str(cwd),
        "shell": False,
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
        "close_fds": True,
    }

    if _is_windows():
        detached = getattr(subprocess, "DETACHED_PROCESS", 0x00000008)
        new_group = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)
        breakaway = getattr(subprocess, "CREATE_BREAKAWAY_FROM_JOB", 0x01000000)
        flag_options = (detached | new_group | breakaway, detached | new_group)
        last_error: OSError | None = None
        for flags in flag_options:
            try:
                return subprocess.Popen(str_command, creationflags=flags, **base_kwargs)
            except OSError as exc:
                last_error = exc
        if last_error is not None:
            raise last_error

    return subprocess.Popen(str_command, start_new_session=True, **base_kwargs)


def default_launcher(command: Sequence[str], cwd: Path) -> object:
    return detached_process_launcher(command, cwd)


def format_command_result(result: CommandResult) -> str:
    lines = [f"$ {' '.join(result.args)}", f"returncode: {result.returncode}"]
    if result.stdout:
        lines.append("stdout:")
        lines.extend(result.stdout.rstrip().splitlines())
    if result.stderr:
        lines.append("stderr:")
        lines.extend(result.stderr.rstrip().splitlines())
    return "\n".join(lines)


def _emit_progress(
    progress_callback: ProgressCallback | None,
    kind: str,
    message: str,
    *,
    details: str = "",
    command_result: CommandResult | None = None,
    result: UpdateResult | None = None,
    log_path: Path | None = None,
) -> None:
    if progress_callback is None:
        return
    progress_callback(
        ProgressEvent(
            kind=kind,
            message=message,
            details=details,
            command_result=command_result,
            result=result,
            log_path=log_path,
        )
    )


def _record_command(
    log: _LogBuffer,
    result: CommandResult,
    progress_callback: ProgressCallback | None,
) -> None:
    log.add_command(result)
    _emit_progress(
        progress_callback,
        "command",
        "Command completed.",
        details=format_command_result(result),
        command_result=result,
    )


def build_relaunch_command(config: UpdaterConfig, repo_root: Path) -> list[str]:
    python_path = resolve_python_path(repo_root, config.python_path, platform_name=config.platform_name)
    app_path = _resolve_under_repo(repo_root, config.app_path)
    return [str(python_path), str(app_path)]


def build_deferred_relaunch_command(
    config: UpdaterConfig,
    repo_root: Path,
    *,
    wait_pid: int,
    wait_timeout_s: float = DEFAULT_DEFERRED_LAUNCH_WAIT_TIMEOUT_S,
) -> tuple[list[str], list[str]]:
    app_command = build_relaunch_command(config, repo_root)
    helper_command = [
        str(Path(sys.executable)),
        "-u",
        str(Path(__file__).resolve()),
        DEFERRED_LAUNCH_ARG,
        "--wait-pid",
        str(int(wait_pid)),
        "--wait-timeout-s",
        f"{float(wait_timeout_s):g}",
        "--cwd",
        str(repo_root),
        "--",
        *app_command,
    ]
    return helper_command, app_command


def relaunch_app(
    config: UpdaterConfig,
    repo_root: Path,
    *,
    launcher: Launcher = default_launcher,
) -> tuple[bool, str, list[str]]:
    command = build_relaunch_command(config, repo_root)
    try:
        launcher(command, repo_root)
    except Exception as exc:
        return False, str(exc), command
    return True, "", command


def relaunch_app_after_process_exit(
    config: UpdaterConfig,
    repo_root: Path,
    *,
    wait_pid: int,
    wait_timeout_s: float = DEFAULT_DEFERRED_LAUNCH_WAIT_TIMEOUT_S,
    launcher: Launcher = default_launcher,
) -> tuple[bool, str, list[str], list[str]]:
    helper_command, app_command = build_deferred_relaunch_command(
        config,
        repo_root,
        wait_pid=wait_pid,
        wait_timeout_s=wait_timeout_s,
    )
    try:
        launcher(helper_command, repo_root)
    except Exception as exc:
        return False, str(exc), helper_command, app_command
    return True, "", helper_command, app_command


def update_result_payload(result: UpdateResult, *, commits: Sequence[str] = ()) -> dict:
    return {
        "status": result.status,
        "message": result.message,
        "branch": result.branch,
        "before_sha": result.before_sha,
        "after_sha": result.after_sha,
        "log_path": str(result.log_path) if result.log_path is not None else "",
        "updated_at_utc": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "commits": [str(commit) for commit in commits],
        "update_source": result.update_source,
        "offline_manifest_path": str(result.offline_manifest_path) if result.offline_manifest_path is not None else "",
        "target_release_version": result.target_release_version,
        "target_release_tag": result.target_release_tag,
        "target_release_sha": result.target_release_sha,
        "release_summary": result.release_summary,
        "release_notes": [str(note) for note in result.release_notes],
        "rollback_version": result.rollback_version,
        "operation": result.operation,
        "before_release_version": result.before_release_version,
        "after_release_version": result.after_release_version,
        "relaunch_authorized": result.relaunch_authorized,
        "safe_to_reopen_current": result.safe_to_reopen_current,
        "machine_data_update_id": result.machine_data_update_id,
        "machine_data_evidence_path": (
            str(result.machine_data_evidence_path)
            if result.machine_data_evidence_path is not None
            else ""
        ),
        "release_manifest_sha256": result.release_manifest_sha256,
        "machine_data_contract": (
            dict(result.machine_data_contract)
            if result.machine_data_contract is not None
            else None
        ),
        "requires_firmware": result.requires_firmware,
    }


def write_latest_update_result(
    result: UpdateResult,
    repo_root: Path,
    *,
    result_path: Path | None = None,
    commits: Sequence[str] = (),
) -> Path:
    path = result_path or default_latest_result_path(repo_root)
    path = path if path.is_absolute() else repo_root / path
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(update_result_payload(result, commits=commits), indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    return path


def _collect_update_commits(
    result: UpdateResult,
    config: UpdaterConfig,
    command_runner: CommandRunner,
) -> tuple[str, ...]:
    if result.repo_root is None:
        return ()
    if result.status not in (STATUS_UPDATED, STATUS_ROLLED_BACK):
        return ()
    if not result.before_sha or not result.after_sha or result.before_sha == result.after_sha:
        return ()
    commit_range = f"{result.before_sha}..{result.after_sha}"
    if result.operation == OPERATION_ROLLBACK:
        commit_range = f"{result.after_sha}..{result.before_sha}"

    log_result = _run_git(
        result.repo_root,
        ["log", "--oneline", commit_range],
        config.git_timeout_s,
        command_runner,
    )
    if log_result.returncode != 0:
        return ()
    return _split_commit_lines(log_result.stdout)


def _maybe_write_latest_update_result(
    config: UpdaterConfig,
    result: UpdateResult,
    fallback_root: Path,
    command_runner: CommandRunner,
) -> Path | None:
    if not config.record_result:
        return None

    repo_root = result.repo_root or fallback_root
    result_path = config.latest_result_path
    if result_path is not None and not result_path.is_absolute():
        result_path = repo_root / result_path
    commits = _collect_update_commits(result, config, command_runner)
    return write_latest_update_result(
        result,
        repo_root,
        result_path=result_path,
        commits=commits,
    )


def _attempt_relaunch(
    config: UpdaterConfig,
    repo_root: Path,
    log: _LogBuffer,
    launcher: Launcher,
    *,
    context: str,
    progress_callback: ProgressCallback | None = None,
) -> str | None:
    if config.no_relaunch:
        log.add(f"{context} relaunch skipped by --no-relaunch.")
        return None

    _emit_progress(progress_callback, "launching_app", "Starting LabCraft...")
    ok, message, command = relaunch_app(config, repo_root, launcher=launcher)
    log.add(f"python: {command[0]}")
    log.add(f"app: {command[1]}")
    log.add(f"{context}_relaunch_command: {' '.join(command)}")
    return None if ok else message


def _make_result(
    status: str,
    message: str,
    *,
    repo_root: Path | None,
    branch: str = "",
    before_sha: str = "",
    after_sha: str = "",
    log_path: Path | None = None,
    update_source: str = UPDATE_SOURCE_ONLINE,
    offline_manifest_path: Path | None = None,
    target_release_version: str = "",
    target_release_tag: str = "",
    target_release_sha: str = "",
    release_summary: str = "",
    release_notes: Sequence[str] = (),
    rollback_version: str = "",
    operation: str = OPERATION_UPDATE,
    before_release_version: str = "",
    after_release_version: str = "",
    relaunch_authorized: bool = True,
    safe_to_reopen_current: bool = True,
    machine_data_update_id: str = "",
    machine_data_evidence_path: Path | None = None,
    release_manifest_sha256: str = "",
    machine_data_contract: Mapping[str, object] | None = None,
    requires_firmware: object = None,
) -> UpdateResult:
    return UpdateResult(
        status=status,
        returncode=EXIT_CODES[status],
        message=message,
        repo_root=repo_root,
        branch=branch,
        before_sha=before_sha,
        after_sha=after_sha,
        log_path=log_path,
        update_source=update_source,
        offline_manifest_path=offline_manifest_path,
        target_release_version=target_release_version,
        target_release_tag=target_release_tag,
        target_release_sha=target_release_sha,
        release_summary=release_summary,
        release_notes=tuple(str(note) for note in release_notes if str(note).strip()),
        rollback_version=rollback_version,
        operation=operation,
        before_release_version=before_release_version,
        after_release_version=after_release_version,
        relaunch_authorized=bool(relaunch_authorized),
        safe_to_reopen_current=bool(safe_to_reopen_current),
        machine_data_update_id=machine_data_update_id,
        machine_data_evidence_path=machine_data_evidence_path,
        release_manifest_sha256=release_manifest_sha256,
        machine_data_contract=machine_data_contract,
        requires_firmware=requires_firmware,
    )


def _make_check_result(
    status: str,
    message: str,
    *,
    repo_root: Path | None,
    branch: str = "",
    upstream: str = "",
    head_sha: str = "",
    upstream_sha: str = "",
    ahead_count: int = 0,
    behind_count: int = 0,
    commits: Sequence[str] = (),
    log_path: Path | None = None,
    update_source: str = UPDATE_SOURCE_ONLINE,
    offline_manifest_path: Path | None = None,
    offline_bundle_path: Path | None = None,
    target_release_version: str = "",
    target_release_tag: str = "",
    target_release_sha: str = "",
    release_summary: str = "",
    release_notes: Sequence[str] = (),
    rollback_version: str = "",
    operation: str = OPERATION_UPDATE,
    before_release_version: str = "",
    after_release_version: str = "",
    legacy_support_required: bool = False,
    release_manifest_sha256: str = "",
    machine_data_contract: Mapping[str, object] | None = None,
    requires_firmware: object = None,
) -> UpdateCheckResult:
    return UpdateCheckResult(
        status=status,
        returncode=CHECK_EXIT_CODES[status],
        message=message,
        repo_root=repo_root,
        branch=branch,
        upstream=upstream,
        head_sha=head_sha,
        upstream_sha=upstream_sha,
        ahead_count=int(ahead_count),
        behind_count=int(behind_count),
        commits=tuple(str(commit) for commit in commits),
        log_path=log_path,
        update_source=update_source,
        offline_manifest_path=offline_manifest_path,
        offline_bundle_path=offline_bundle_path,
        target_release_version=target_release_version,
        target_release_tag=target_release_tag,
        target_release_sha=target_release_sha,
        release_summary=release_summary,
        release_notes=tuple(str(note) for note in release_notes if str(note).strip()),
        rollback_version=rollback_version,
        operation=operation,
        before_release_version=before_release_version,
        after_release_version=after_release_version,
        legacy_support_required=bool(legacy_support_required),
        release_manifest_sha256=release_manifest_sha256,
        machine_data_contract=machine_data_contract,
        requires_firmware=requires_firmware,
    )


def _machine_data_import_root(
    repo_root: Path,
    *,
    updater_script: Path | None = None,
) -> Path:
    requested_root = Path(repo_root).resolve(strict=False)
    script_path = Path(__file__ if updater_script is None else updater_script).resolve(strict=False)
    script_root = script_path.parents[1]
    script_interface = script_root / "FreeRTOS-interface"
    if (
        script_root != requested_root
        and (script_interface / "MachineDataUpdate.py").is_file()
    ):
        return script_interface
    return requested_root / "FreeRTOS-interface"


def _require_full_commit(result: CommandResult, label: str) -> str:
    commit = result.stdout.strip() if result.returncode == 0 else ""
    if (
        len(commit) != 40
        or commit != commit.lower()
        or any(character not in "0123456789abcdef" for character in commit)
    ):
        detail = result.stderr.strip()
        suffix = f" ({detail})" if detail else ""
        raise SourceBindingRecoveryError(f"Could not resolve the exact {label} commit{suffix}.")
    return commit


def prepare_rc2_source_binding_recovery(
    config: UpdaterConfig,
    *,
    command_runner: CommandRunner = default_command_runner,
    updater_script: Path | None = None,
) -> UpdaterConfig:
    """Derive a fresh exact binding for the one affected rc.2 updater path."""

    if not config.recover_rc2_source_binding:
        return config
    supplied_identity = {
        "machine_uuid": config.machine_uuid,
        "machine_id": config.machine_id,
        "activation_id": config.activation_id,
        "migration_id": config.migration_id,
        "active_pointer_sha256": config.active_pointer_sha256,
        "source_app_version": config.source_app_version,
        "source_commit": config.source_commit,
        "update_request_id": config.update_request_id,
    }
    if any(str(value or "").strip() for value in supplied_identity.values()):
        raise SourceBindingRecoveryError(
            "Recovery identity fields must be derived from the authorized store, not supplied manually."
        )
    if (
        config.rollback
        or config.offline_manifest_path is not None
        or config.wait_pid is not None
        or not config.gui
        or not config.no_relaunch
        or not config.record_result
        or config.relaunch_on_failure
    ):
        raise SourceBindingRecoveryError(
            "rc.2 source-binding recovery requires an attended online GUI update with no automatic relaunch."
        )
    if config.machine_data_root is None:
        raise SourceBindingRecoveryError("--machine-data-root is required for rc.2 recovery.")
    if not config.target_release:
        raise SourceBindingRecoveryError("--target-release is required for rc.2 recovery.")
    if not config.support_operator or not config.support_reason or not config.support_reference:
        raise SourceBindingRecoveryError(
            "Support operator, reason, and failed-launch reference are required for rc.2 recovery."
        )

    requested_root = Path(config.repo_root).resolve(strict=False)
    source_top = _run_git(
        requested_root,
        ["rev-parse", "--show-toplevel"],
        config.git_timeout_s,
        command_runner,
    )
    if source_top.returncode != 0 or not source_top.stdout.strip():
        raise SourceBindingRecoveryError("The rc.2 installation is not a Git checkout.")
    source_root = Path(source_top.stdout.strip()).resolve(strict=False)
    source_version = _read_worktree_release_version(source_root)
    if source_version != RC2_SOURCE_BINDING_RECOVERY_VERSION:
        raise SourceBindingRecoveryError(
            f"Recovery is limited to {RC2_SOURCE_BINDING_RECOVERY_VERSION}; found {source_version}."
        )
    source_commit = _require_full_commit(
        _run_git(source_root, ["rev-parse", "HEAD"], config.git_timeout_s, command_runner),
        "source",
    )

    script_path = Path(__file__ if updater_script is None else updater_script).resolve(strict=False)
    candidate_root = script_path.parents[1]
    if candidate_root == source_root:
        raise SourceBindingRecoveryError(
            "Recovery must run from a separately qualified target checkout."
        )
    candidate_top = _run_git(
        candidate_root,
        ["rev-parse", "--show-toplevel"],
        config.git_timeout_s,
        command_runner,
    )
    if (
        candidate_top.returncode != 0
        or Path(candidate_top.stdout.strip()).resolve(strict=False) != candidate_root
    ):
        raise SourceBindingRecoveryError("The recovery updater is not in its own Git checkout.")
    candidate_version = _read_worktree_release_version(candidate_root)
    if candidate_version != config.target_release:
        raise SourceBindingRecoveryError(
            "The recovery updater VERSION does not equal the requested target release."
        )
    candidate_commit = _require_full_commit(
        _run_git(candidate_root, ["rev-parse", "HEAD"], config.git_timeout_s, command_runner),
        "recovery updater",
    )
    candidate_status = _run_git(
        candidate_root,
        ["status", "--porcelain"],
        config.git_timeout_s,
        command_runner,
    )
    if candidate_status.returncode != 0 or candidate_status.stdout.strip():
        raise SourceBindingRecoveryError(
            "The separately qualified recovery updater checkout is not clean."
        )
    target_commit = _require_full_commit(
        _run_git(
            source_root,
            ["rev-parse", f"refs/tags/{config.target_release}^{{commit}}"],
            config.git_timeout_s,
            command_runner,
        ),
        "target tag",
    )
    if candidate_commit != target_commit:
        raise SourceBindingRecoveryError(
            "The recovery updater commit does not equal the requested target tag commit."
        )

    interface_root = _machine_data_import_root(source_root, updater_script=script_path)
    if str(interface_root) not in sys.path:
        sys.path.insert(0, str(interface_root))
    from MachineData import (
        build_machine_data_paths,
        parse_machine_identity,
        require_authorized_active_machine,
        resolve_machine_data_base,
    )
    from MachineDataArchive import sha256_bytes
    from MachineDataUpdate import (
        UpdateLaunchBinding,
        commit_identities_match,
        load_current_release_machine_data_contract,
        load_deployment_anchor,
        validate_deployment_anchor,
    )

    base = resolve_machine_data_base(
        app_local_data_root=Path(config.machine_data_root).resolve(strict=False).parent,
        repo_root=source_root,
        explicit_root=config.machine_data_root,
    )
    try:
        pointer_bytes = base.active_machine_path.read_bytes()
        active = require_authorized_active_machine(json.loads(pointer_bytes.decode("utf-8")))
        paths = build_machine_data_paths(base, active.machine_uuid)
        identity = parse_machine_identity(
            json.loads(paths.identity_path.read_text(encoding="utf-8"))
        )
    except Exception as exc:
        raise SourceBindingRecoveryError(
            f"The authorized rc.2 machine identity could not be read: {exc}"
        ) from exc
    contract = load_current_release_machine_data_contract(source_root, source_version)
    if contract is None:
        raise SourceBindingRecoveryError("The rc.2 release preservation contract is missing.")
    anchor = load_deployment_anchor(paths.deployment_anchor_path)
    anchor_commit = str(anchor.get("app_commit") or "")
    if (
        anchor.get("authorization_kind") != "genesis"
        or anchor.get("app_version") != RC2_SOURCE_BINDING_RECOVERY_VERSION
        or len(anchor_commit) != 12
        or not commit_identities_match(anchor_commit, source_commit)
    ):
        raise SourceBindingRecoveryError(
            "The deployment anchor is not an affected rc.2 short-commit genesis anchor."
        )
    validate_deployment_anchor(
        paths,
        active,
        app_version=source_version,
        app_commit=source_commit,
        release_contract=contract,
    )
    if identity.machine_id != active.machine_id or identity.machine_uuid != active.machine_uuid:
        raise SourceBindingRecoveryError("The active pointer and machine identity differ.")

    support_reference = Path(config.support_reference).expanduser().resolve(strict=False)
    history_root = paths.update_history_root.resolve(strict=False)
    if (
        history_root not in support_reference.parents
        or not support_reference.is_file()
        or support_reference.parent
        not in {
            paths.update_history_root / "launcher_logs",
            paths.update_history_root / "updater_logs",
        }
    ):
        raise SourceBindingRecoveryError(
            "The failed-launch reference must be an existing file in this machine's update history."
        )
    try:
        support_text = support_reference.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise SourceBindingRecoveryError(
            f"The failed-launch reference could not be read: {exc}"
        ) from exc
    if "source_binding_mismatch" not in support_text:
        raise SourceBindingRecoveryError(
            "The failed-launch reference does not record the rc.2 source-binding defect."
        )

    request_id = str(uuid4())
    binding = UpdateLaunchBinding(
        machine_data_root=base.root,
        machine_id=identity.machine_id,
        machine_uuid=identity.machine_uuid,
        activation_id=active.activation_id,
        migration_id=active.migration_id,
        active_pointer_sha256=sha256_bytes(pointer_bytes),
        source_app_version=source_version,
        source_commit=source_commit,
        request_id=request_id,
    )
    return replace(
        config,
        repo_root=source_root,
        machine_data_root=binding.machine_data_root,
        machine_uuid=binding.machine_uuid,
        machine_id=binding.machine_id,
        activation_id=binding.activation_id,
        migration_id=binding.migration_id,
        active_pointer_sha256=binding.active_pointer_sha256,
        source_app_version=binding.source_app_version,
        source_commit=binding.source_commit,
        update_request_id=binding.request_id,
        log_path=(
            paths.update_history_root
            / "updater_logs"
            / f"{binding.request_id}.log"
        ),
        latest_result_path=paths.latest_update_ui_result_path,
    )


def _begin_machine_data_protection(
    config: UpdaterConfig,
    *,
    repo_root: Path,
    before_release_version: str,
    before_sha: str,
    target_info: ReleaseTargetInfo | None,
    operation: str,
    update_source: str,
):
    """Prepare external preservation and return its live locked transaction."""

    if not config.machine_data_required:
        return None
    interface_root = _machine_data_import_root(repo_root)
    if str(interface_root) not in sys.path:
        sys.path.insert(0, str(interface_root))

    from MachineData import build_machine_data_paths, resolve_machine_data_base
    from MachineDataCompatibility import (
        create_legacy_compatibility_export,
        load_compatibility_catalog,
    )
    from MachineDataUpdate import (
        MachineDataUpdateError,
        UpdateLaunchBinding,
        UpdateTarget,
        begin_update_preservation,
        commit_identities_match,
        load_deployment_anchor,
    )

    if target_info is None:
        raise MachineDataUpdateError(
            "target_contract_missing",
            "The resolved update target has no verified release manifest.",
        )
    if config.machine_data_root is None:
        raise MachineDataUpdateError("invalid_binding", "--machine-data-root is required.")
    if (
        config.source_app_version != before_release_version
        or not commit_identities_match(config.source_commit, before_sha)
    ):
        raise MachineDataUpdateError(
            "source_binding_mismatch",
            "The running app version/commit differs from the checkout being updated.",
        )
    binding = UpdateLaunchBinding(
        machine_data_root=config.machine_data_root,
        machine_id=config.machine_id,
        machine_uuid=config.machine_uuid,
        activation_id=config.activation_id,
        migration_id=config.migration_id,
        active_pointer_sha256=config.active_pointer_sha256,
        source_app_version=config.source_app_version,
        source_commit=before_sha,
        request_id=config.update_request_id,
    )

    target_contract = target_info.machine_data_contract
    legacy_profile = None
    if target_contract is None:
        if operation != OPERATION_ROLLBACK:
            raise MachineDataUpdateError(
                "target_contract_missing",
                "Forward updates require the target machine-data preservation contract.",
            )
        if not config.allow_legacy_rollback:
            raise MachineDataUpdateError(
                "legacy_support_required",
                "This legacy rollback requires the reviewed support workflow and attestations.",
            )
        legacy_profile = load_compatibility_catalog().match(
            tag=target_info.tag,
            commit_sha=target_info.sha,
            release_manifest_sha256=target_info.release_manifest_sha256,
        )
        base = resolve_machine_data_base(
            app_local_data_root=binding.machine_data_root.parent,
            repo_root=repo_root,
            explicit_root=binding.machine_data_root,
        )
        paths = build_machine_data_paths(base, binding.machine_uuid)
        target_contract = dict(load_deployment_anchor(paths.deployment_anchor_path)["release_contract"])

    target = UpdateTarget(
        operation=operation,
        version=target_info.version,
        tag=target_info.tag,
        commit=target_info.sha,
        update_source=update_source,
        release_manifest_sha256=target_info.release_manifest_sha256,
        machine_data_contract=target_contract,
        requires_firmware=target_info.requires_firmware,
    )
    prepared = begin_update_preservation(binding, target, repo_root=repo_root)
    try:
        if legacy_profile is not None:
            create_legacy_compatibility_export(
                prepared,
                repo_root=repo_root,
                operator=config.support_operator,
                reason=config.support_reason,
                machine_id_confirmation=config.machine_id_confirmation,
                service_record_reference=config.support_reference,
                firmware_attestation=config.firmware_attestation,
            )
        return prepared
    except Exception:
        prepared.close()
        raise


def _execution_data_install_preflight(
    config, *, repo_root, target_info, before_sha, before_release_version,
    operation, update_source, offline_manifest_path, log_path, command_runner,
    log, progress_callback, prepared,
):
    """Recheck after backup; close any preservation transaction on refusal."""
    try:
        enforced = _validate_execution_data_target(
            repo_root, target_info, config=config, command_runner=command_runner,
            log=log, progress_callback=progress_callback,
        )
        return enforced, None
    except ReleaseMetadataError as exc:
        evidence_path = None
        recovery_required = False
        message = exc.message
        if prepared is not None:
            try:
                evidence_path = prepared.fail(message, recovery_required=False)
            except Exception as receipt_error:
                recovery_required = True
                message += f" Preservation failure receipt could not be completed: {receipt_error}"
            finally:
                prepared.close()
        status = (STATUS_RECOVERY_REQUIRED if recovery_required else
                  STATUS_ROLLBACK_TARGET_INVALID if operation == OPERATION_ROLLBACK else
                  STATUS_GIT_PULL_FAILED)
        return False, _make_result(
            status, message, repo_root=repo_root, before_sha=before_sha, after_sha=before_sha,
            log_path=log_path, update_source=update_source, offline_manifest_path=offline_manifest_path,
            operation=operation, before_release_version=before_release_version,
            relaunch_authorized=False, safe_to_reopen_current=not recovery_required,
            machine_data_update_id=prepared.update_id if prepared is not None else "",
            machine_data_evidence_path=evidence_path, **_release_fields(target_info),
        )


def _checkout_is_unchanged_after_failed_git(
    repo_root: Path,
    *,
    before_sha: str,
    config: UpdaterConfig,
    command_runner: CommandRunner,
    log: _LogBuffer,
    progress_callback: ProgressCallback | None,
) -> tuple[bool, str]:
    """Prove a failed destructive Git command left HEAD and worktree exact."""

    head = _run_git(repo_root, ["rev-parse", "HEAD"], config.git_timeout_s, command_runner)
    _record_command(log, head, progress_callback)
    status = _run_git(repo_root, ["status", "--porcelain"], config.git_timeout_s, command_runner)
    _record_command(log, status, progress_callback)
    observed_head = head.stdout.strip() if head.returncode == 0 else ""
    unchanged = (
        bool(observed_head)
        and observed_head == before_sha
        and status.returncode == 0
        and not status.stdout.strip()
    )
    return unchanged, observed_head


def _parse_rev_list_counts(text: str) -> tuple[int, int] | None:
    parts = str(text or "").strip().split()
    if len(parts) < 2:
        return None
    try:
        return int(parts[0]), int(parts[1])
    except ValueError:
        return None


def _split_commit_lines(text: str) -> tuple[str, ...]:
    return tuple(line.strip() for line in str(text or "").splitlines() if line.strip())


def run_update_check(
    config: UpdaterConfig,
    *,
    command_runner: CommandRunner = default_command_runner,
) -> UpdateCheckResult:
    requested_root = Path(config.repo_root).resolve()
    log = _LogBuffer()
    log.add("LabCraft update check started.")
    log.add(f"platform: {platform.platform()}")
    log.add(f"requested_repo_root: {requested_root}")

    log_path = Path(config.log_path).resolve() if config.log_path is not None else default_log_path(requested_root)

    top_level = _run_git(requested_root, ["rev-parse", "--show-toplevel"], config.git_timeout_s, command_runner)
    log.add_command(top_level)
    if top_level.returncode != 0 or not top_level.stdout.strip():
        return _finish_check_result(
            _make_check_result(
                STATUS_NOT_GIT_REPO,
                "Update check cannot continue because the selected path is not a Git checkout.",
                repo_root=None,
                log_path=log_path,
            ),
            log,
            log_path,
        )

    repo_root = Path(top_level.stdout.strip()).resolve()
    if config.log_path is None:
        log_path = default_log_path(repo_root)
    log.add(f"repo_root: {repo_root}")

    branch_result = _run_git(repo_root, ["branch", "--show-current"], config.git_timeout_s, command_runner)
    log.add_command(branch_result)
    branch = branch_result.stdout.strip() if branch_result.returncode == 0 else ""

    head_result = _run_git(repo_root, ["rev-parse", "HEAD"], config.git_timeout_s, command_runner)
    log.add_command(head_result)
    head_sha = head_result.stdout.strip() if head_result.returncode == 0 else ""

    status_result = _run_git(repo_root, ["status", "--porcelain"], config.git_timeout_s, command_runner)
    log.add_command(status_result)
    if status_result.returncode != 0:
        return _finish_check_result(
            _make_check_result(
                STATUS_FETCH_FAILED,
                "Update check cannot continue because Git status failed.",
                repo_root=repo_root,
                branch=branch,
                head_sha=head_sha,
                log_path=log_path,
            ),
            log,
            log_path,
        )
    if status_result.stdout.strip():
        return _finish_check_result(
            _make_check_result(
                STATUS_DIRTY_WORKTREE,
                "Update check found local developer changes. Contact support before updating.",
                repo_root=repo_root,
                branch=branch,
                head_sha=head_sha,
                log_path=log_path,
            ),
            log,
            log_path,
        )

    if config.offline_manifest_path is not None:
        try:
            offline_info = _prepare_offline_update_ref(
                repo_root,
                manifest_path=config.offline_manifest_path,
                branch=branch,
                config=config,
                log=log,
                command_runner=command_runner,
            )
        except OfflineBundleError as exc:
            if exc.command_result is not None:
                log.add(f"offline_error_command: {' '.join(exc.command_result.args)}")
            return _finish_check_result(
                _make_check_result(
                    STATUS_OFFLINE_BUNDLE_INVALID,
                    str(exc.message),
                    repo_root=repo_root,
                    branch=branch,
                    head_sha=head_sha,
                    log_path=log_path,
                    update_source=UPDATE_SOURCE_OFFLINE,
                    offline_manifest_path=_resolve_offline_manifest_path(repo_root, config.offline_manifest_path),
                ),
                log,
                log_path,
            )

        count_result = _run_git(
            repo_root,
            ["rev-list", "--left-right", "--count", f"HEAD...{_offline_update_target_ref()}"],
            config.git_timeout_s,
            command_runner,
        )
        log.add_command(count_result)
        counts = _parse_rev_list_counts(count_result.stdout)
        if count_result.returncode != 0 or counts is None:
            return _finish_check_result(
                _make_check_result(
                    STATUS_OFFLINE_BUNDLE_INVALID,
                    "Update check could not compare this checkout with the offline bundle.",
                    repo_root=repo_root,
                    branch=branch,
                    upstream=OFFLINE_UPDATE_REF,
                    head_sha=head_sha,
                    upstream_sha=offline_info.head_sha,
                    log_path=log_path,
                    update_source=UPDATE_SOURCE_OFFLINE,
                    offline_manifest_path=offline_info.manifest_path,
                    offline_bundle_path=offline_info.bundle_path,
                    **_release_fields(offline_info.release_info),
                ),
                log,
                log_path,
            )

        ahead_count, behind_count = counts
        if ahead_count > 0 and behind_count > 0:
            diverged_message = "This checkout has diverged from the offline update bundle. Contact support before updating."
            if offline_info.release_info is not None:
                diverged_message = f"This checkout has diverged from offline release {offline_info.release_info.version}. Contact support before updating."
            return _finish_check_result(
                _make_check_result(
                    STATUS_DIVERGED,
                    diverged_message,
                    repo_root=repo_root,
                    branch=branch,
                    upstream=OFFLINE_UPDATE_REF,
                    head_sha=head_sha,
                    upstream_sha=offline_info.head_sha,
                    ahead_count=ahead_count,
                    behind_count=behind_count,
                    log_path=log_path,
                    update_source=UPDATE_SOURCE_OFFLINE,
                    offline_manifest_path=offline_info.manifest_path,
                    offline_bundle_path=offline_info.bundle_path,
                    **_release_fields(offline_info.release_info),
                ),
                log,
                log_path,
            )

        if behind_count > 0:
            log_result = _run_git(
                repo_root,
                ["log", "--oneline", f"HEAD..{_offline_update_target_ref()}"],
                config.git_timeout_s,
                command_runner,
            )
            log.add_command(log_result)
            commits = _split_commit_lines(log_result.stdout) if log_result.returncode == 0 else ()
            update_message = f"{behind_count} offline update commit{'s' if behind_count != 1 else ''} available."
            if offline_info.release_info is not None:
                update_message = f"LabCraft {offline_info.release_info.version} is available from the offline bundle."
            return _finish_check_result(
                _make_check_result(
                    STATUS_UPDATE_AVAILABLE,
                    update_message,
                    repo_root=repo_root,
                    branch=branch,
                    upstream=OFFLINE_UPDATE_REF,
                    head_sha=head_sha,
                    upstream_sha=offline_info.head_sha,
                    ahead_count=ahead_count,
                    behind_count=behind_count,
                    commits=commits,
                    log_path=log_path,
                    update_source=UPDATE_SOURCE_OFFLINE,
                    offline_manifest_path=offline_info.manifest_path,
                    offline_bundle_path=offline_info.bundle_path,
                    **_release_fields(offline_info.release_info),
                ),
                log,
                log_path,
            )

        message = "LabCraft is up to date with the offline update bundle."
        if offline_info.release_info is not None:
            message = f"LabCraft is up to date with offline release {offline_info.release_info.version}."
        if ahead_count > 0:
            message = "No offline update is available. This checkout has local commits not present in the offline bundle."
            if offline_info.release_info is not None:
                message = (
                    f"No offline update is available. This checkout has local commits not present in "
                    f"offline release {offline_info.release_info.version}. Contact support before updating."
                )
        return _finish_check_result(
            _make_check_result(
                STATUS_UP_TO_DATE,
                message,
                repo_root=repo_root,
                branch=branch,
                upstream=OFFLINE_UPDATE_REF,
                head_sha=head_sha,
                upstream_sha=offline_info.head_sha,
                ahead_count=ahead_count,
                behind_count=behind_count,
                log_path=log_path,
                update_source=UPDATE_SOURCE_OFFLINE,
                offline_manifest_path=offline_info.manifest_path,
                offline_bundle_path=offline_info.bundle_path,
                **_release_fields(offline_info.release_info),
            ),
            log,
            log_path,
        )

    upstream_result = _run_git(repo_root, ["rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}"], config.git_timeout_s, command_runner)
    log.add_command(upstream_result)
    if upstream_result.returncode != 0 or not upstream_result.stdout.strip():
        return _finish_check_result(
            _make_check_result(
                STATUS_NO_UPSTREAM,
                "Update check cannot find an upstream branch for this checkout. Contact support.",
                repo_root=repo_root,
                branch=branch,
                head_sha=head_sha,
                log_path=log_path,
            ),
            log,
            log_path,
        )
    upstream = upstream_result.stdout.strip()

    fetch_result = _run_git(repo_root, ["fetch", "--prune", "--tags"], config.git_timeout_s, command_runner)
    log.add_command(fetch_result)
    if fetch_result.returncode != 0:
        return _finish_check_result(
            _make_check_result(
                STATUS_FETCH_FAILED,
                "Update check could not contact the remote repository. Check network access or contact support.",
                repo_root=repo_root,
                branch=branch,
                upstream=upstream,
                head_sha=head_sha,
                log_path=log_path,
            ),
            log,
            log_path,
        )

    try:
        channel_label = _release_channel_label(config.release_channel)
        release_info = _resolve_release_target(
            repo_root,
            upstream=upstream,
            config=config,
            command_runner=command_runner,
            log=log,
            target_release=config.target_release,
        )
    except ReleaseMetadataError as exc:
        return _finish_check_result(
            _make_check_result(
                STATUS_FETCH_FAILED,
                f"Update check could not resolve the latest {channel_label} release metadata. {exc.message}",
                repo_root=repo_root,
                branch=branch,
                upstream=upstream,
                head_sha=head_sha,
                log_path=log_path,
            ),
            log,
            log_path,
        )

    count_result = _run_git(repo_root, ["rev-list", "--left-right", "--count", f"HEAD...{release_info.sha}"], config.git_timeout_s, command_runner)
    log.add_command(count_result)
    counts = _parse_rev_list_counts(count_result.stdout)
    if count_result.returncode != 0 or counts is None:
        return _finish_check_result(
            _make_check_result(
                STATUS_FETCH_FAILED,
                "Update check could not compare this checkout with the selected release. Contact support.",
                repo_root=repo_root,
                branch=branch,
                upstream=upstream,
                head_sha=head_sha,
                upstream_sha=release_info.sha,
                log_path=log_path,
                **_release_fields(release_info),
            ),
            log,
            log_path,
        )

    ahead_count, behind_count = counts
    if ahead_count > 0 and behind_count > 0:
        return _finish_check_result(
            _make_check_result(
                STATUS_DIVERGED,
                f"This checkout has diverged from {release_info.version}. Contact support before updating.",
                repo_root=repo_root,
                branch=branch,
                upstream=upstream,
                head_sha=head_sha,
                upstream_sha=release_info.sha,
                ahead_count=ahead_count,
                behind_count=behind_count,
                log_path=log_path,
                **_release_fields(release_info),
            ),
            log,
            log_path,
        )

    commits: tuple[str, ...] = ()
    if behind_count > 0:
        log_result = _run_git(repo_root, ["log", "--oneline", f"HEAD..{release_info.tag}"], config.git_timeout_s, command_runner)
        log.add_command(log_result)
        commits = _split_commit_lines(log_result.stdout) if log_result.returncode == 0 else ()
        return _finish_check_result(
            _make_check_result(
                STATUS_UPDATE_AVAILABLE,
                f"LabCraft {release_info.version} is available.",
                repo_root=repo_root,
                branch=branch,
                upstream=upstream,
                head_sha=head_sha,
                upstream_sha=release_info.sha,
                ahead_count=ahead_count,
                behind_count=behind_count,
                commits=commits,
                log_path=log_path,
                **_release_fields(release_info),
            ),
            log,
            log_path,
        )

    message = f"LabCraft is up to date with {release_info.version}."
    if ahead_count > 0:
        message = (
            f"No {channel_label} update is available. This checkout has local commits not present in {release_info.version}. "
            "Contact support before updating."
        )
    return _finish_check_result(
        _make_check_result(
            STATUS_UP_TO_DATE,
            message,
            repo_root=repo_root,
            branch=branch,
            upstream=upstream,
            head_sha=head_sha,
            upstream_sha=release_info.sha,
            ahead_count=ahead_count,
            behind_count=behind_count,
            log_path=log_path,
            **_release_fields(release_info),
        ),
        log,
        log_path,
    )


def _finish_check_result(result: UpdateCheckResult, log: _LogBuffer, log_path: Path) -> UpdateCheckResult:
    result = UpdateCheckResult(
        status=result.status,
        returncode=result.returncode,
        message=result.message,
        repo_root=result.repo_root,
        branch=result.branch,
        upstream=result.upstream,
        head_sha=result.head_sha,
        upstream_sha=result.upstream_sha,
        ahead_count=result.ahead_count,
        behind_count=result.behind_count,
        commits=result.commits,
        log_path=log_path,
        update_source=result.update_source,
        offline_manifest_path=result.offline_manifest_path,
        offline_bundle_path=result.offline_bundle_path,
        target_release_version=result.target_release_version,
        target_release_tag=result.target_release_tag,
        target_release_sha=result.target_release_sha,
        release_summary=result.release_summary,
        release_notes=result.release_notes,
        rollback_version=result.rollback_version,
        operation=result.operation,
        before_release_version=result.before_release_version,
        after_release_version=result.after_release_version,
    )
    log.add(f"status: {result.status}")
    log.add(result.message)
    log.write(log_path)
    return result


def run_update_check_with_offline_fallback(
    config: UpdaterConfig,
    *,
    command_runner: CommandRunner = default_command_runner,
    manifest_paths: Sequence[Path | str] | None = None,
    search_roots: Sequence[Path | str] | None = None,
) -> UpdateCheckResult:
    online_result = run_update_check(config, command_runner=command_runner)
    if online_result.status != STATUS_FETCH_FAILED:
        return online_result

    candidates = (
        _sort_offline_manifest_candidates(manifest_paths)
        if manifest_paths is not None
        else _sort_offline_manifest_candidates(find_offline_update_manifests(search_roots))
    )
    first_up_to_date: UpdateCheckResult | None = None
    for manifest_path in candidates:
        offline_config = replace(config, offline_manifest_path=Path(manifest_path))
        offline_result = run_update_check(offline_config, command_runner=command_runner)
        if offline_result.status == STATUS_UPDATE_AVAILABLE:
            return offline_result
        if offline_result.status == STATUS_UP_TO_DATE and first_up_to_date is None:
            first_up_to_date = offline_result

    if first_up_to_date is not None:
        return first_up_to_date

    return replace(
        online_result,
        message=f"{online_result.message} No usable offline update bundle was found.",
    )


def run_rollback_check_with_offline_fallback(
    config: UpdaterConfig,
    *,
    command_runner: CommandRunner = default_command_runner,
    manifest_paths: Sequence[Path | str] | None = None,
    search_roots: Sequence[Path | str] | None = None,
) -> UpdateCheckResult:
    online_result = run_rollback_check(config, command_runner=command_runner)
    if online_result.status != STATUS_FETCH_FAILED:
        return online_result

    candidates = (
        _sort_offline_manifest_candidates(manifest_paths)
        if manifest_paths is not None
        else _sort_offline_manifest_candidates(find_offline_update_manifests(search_roots))
    )
    for manifest_path in candidates:
        offline_config = replace(config, offline_manifest_path=Path(manifest_path))
        offline_result = run_rollback_check(offline_config, command_runner=command_runner)
        if offline_result.status == STATUS_ROLLBACK_AVAILABLE:
            before_version = str(offline_result.before_release_version or "")
            after_version = str(
                offline_result.after_release_version
                or offline_result.target_release_version
                or ""
            )
            if before_version and after_version and before_version == after_version:
                continue
            return offline_result

    return replace(
        online_result,
        message=f"{online_result.message} No usable offline rollback bundle was found.",
    )


def run_rollback_check(
    config: UpdaterConfig,
    *,
    command_runner: CommandRunner = default_command_runner,
) -> UpdateCheckResult:
    requested_root = Path(config.repo_root).resolve()
    log = _LogBuffer()
    log.add("LabCraft rollback check started.")
    log.add(f"platform: {platform.platform()}")
    log.add(f"requested_repo_root: {requested_root}")

    log_path = Path(config.log_path).resolve() if config.log_path is not None else default_log_path(requested_root)

    top_level = _run_git(requested_root, ["rev-parse", "--show-toplevel"], config.git_timeout_s, command_runner)
    log.add_command(top_level)
    if top_level.returncode != 0 or not top_level.stdout.strip():
        return _finish_check_result(
            _make_check_result(
                STATUS_NOT_GIT_REPO,
                "Rollback check cannot continue because the selected path is not a Git checkout.",
                repo_root=None,
                log_path=log_path,
                operation=OPERATION_ROLLBACK,
            ),
            log,
            log_path,
        )

    repo_root = Path(top_level.stdout.strip()).resolve()
    if config.log_path is None:
        log_path = default_log_path(repo_root)
    log.add(f"repo_root: {repo_root}")

    branch_result = _run_git(repo_root, ["branch", "--show-current"], config.git_timeout_s, command_runner)
    log.add_command(branch_result)
    branch = branch_result.stdout.strip() if branch_result.returncode == 0 else ""

    head_result = _run_git(repo_root, ["rev-parse", "HEAD"], config.git_timeout_s, command_runner)
    log.add_command(head_result)
    head_sha = head_result.stdout.strip() if head_result.returncode == 0 else ""

    update_source = UPDATE_SOURCE_OFFLINE if config.offline_manifest_path is not None else UPDATE_SOURCE_ONLINE
    resolved_offline_manifest_path = (
        _resolve_offline_manifest_path(repo_root, config.offline_manifest_path)
        if config.offline_manifest_path is not None
        else None
    )

    status_result = _run_git(repo_root, ["status", "--porcelain"], config.git_timeout_s, command_runner)
    log.add_command(status_result)
    if status_result.returncode != 0:
        return _finish_check_result(
            _make_check_result(
                STATUS_ROLLBACK_TARGET_INVALID,
                "Rollback check cannot continue because Git status failed.",
                repo_root=repo_root,
                branch=branch,
                head_sha=head_sha,
                log_path=log_path,
                update_source=update_source,
                offline_manifest_path=resolved_offline_manifest_path,
                operation=OPERATION_ROLLBACK,
            ),
            log,
            log_path,
        )
    if status_result.stdout.strip():
        return _finish_check_result(
            _make_check_result(
                STATUS_DIRTY_WORKTREE,
                "Rollback check found local developer changes. Contact support before rolling back.",
                repo_root=repo_root,
                branch=branch,
                head_sha=head_sha,
                log_path=log_path,
                update_source=update_source,
                offline_manifest_path=resolved_offline_manifest_path,
                operation=OPERATION_ROLLBACK,
            ),
            log,
            log_path,
        )

    try:
        before_release_version = _read_worktree_release_version(repo_root)
    except ReleaseMetadataError as exc:
        return _finish_check_result(
            _make_check_result(
                STATUS_ROLLBACK_TARGET_INVALID,
                f"Rollback check cannot resolve the current release version. {exc.message}",
                repo_root=repo_root,
                branch=branch,
                head_sha=head_sha,
                log_path=log_path,
                update_source=update_source,
                offline_manifest_path=resolved_offline_manifest_path,
                operation=OPERATION_ROLLBACK,
            ),
            log,
            log_path,
        )
    log.add(f"before_release_version: {before_release_version}")

    if config.offline_manifest_path is not None:
        try:
            offline_info = _prepare_offline_update_ref(
                repo_root,
                manifest_path=config.offline_manifest_path,
                branch=branch,
                config=config,
                log=log,
                command_runner=command_runner,
            )
        except OfflineBundleError as exc:
            if exc.command_result is not None:
                log.add(f"offline_error_command: {' '.join(exc.command_result.args)}")
            return _finish_check_result(
                _make_check_result(
                    STATUS_OFFLINE_BUNDLE_INVALID,
                    str(exc.message),
                    repo_root=repo_root,
                    branch=branch,
                    upstream=OFFLINE_UPDATE_REF,
                    head_sha=head_sha,
                    log_path=log_path,
                    update_source=UPDATE_SOURCE_OFFLINE,
                    offline_manifest_path=resolved_offline_manifest_path,
                    operation=OPERATION_ROLLBACK,
                    before_release_version=before_release_version,
                ),
                log,
                log_path,
            )

        if offline_info.release_info is None:
            return _finish_check_result(
                _make_check_result(
                    STATUS_OFFLINE_BUNDLE_INVALID,
                    "Offline rollback requires a release-aware offline bundle.",
                    repo_root=repo_root,
                    branch=branch,
                    upstream=OFFLINE_UPDATE_REF,
                    head_sha=head_sha,
                    upstream_sha=offline_info.head_sha,
                    log_path=log_path,
                    update_source=UPDATE_SOURCE_OFFLINE,
                    offline_manifest_path=offline_info.manifest_path,
                    offline_bundle_path=offline_info.bundle_path,
                    operation=OPERATION_ROLLBACK,
                    before_release_version=before_release_version,
                ),
                log,
                log_path,
            )

        target_info = offline_info.release_info
        legacy_support_required = target_info.machine_data_contract is None
        return _finish_check_result(
            _make_check_result(
                STATUS_ROLLBACK_AVAILABLE,
                f"Rollback is available from {before_release_version} to {target_info.version} using the offline bundle.",
                repo_root=repo_root,
                branch=branch,
                upstream=OFFLINE_UPDATE_REF,
                head_sha=head_sha,
                upstream_sha=offline_info.head_sha,
                log_path=log_path,
                update_source=UPDATE_SOURCE_OFFLINE,
                offline_manifest_path=offline_info.manifest_path,
                offline_bundle_path=offline_info.bundle_path,
                operation=OPERATION_ROLLBACK,
                before_release_version=before_release_version,
                after_release_version=target_info.version,
                legacy_support_required=legacy_support_required,
                **_release_fields(target_info),
            ),
            log,
            log_path,
        )

    fetch_result = _run_git(repo_root, ["fetch", "--prune", "--tags"], config.git_timeout_s, command_runner)
    log.add_command(fetch_result)
    if fetch_result.returncode != 0:
        return _finish_check_result(
            _make_check_result(
                STATUS_FETCH_FAILED,
                "Rollback check could not fetch release tags. Check network access or contact support.",
                repo_root=repo_root,
                branch=branch,
                head_sha=head_sha,
                log_path=log_path,
                operation=OPERATION_ROLLBACK,
                before_release_version=before_release_version,
            ),
            log,
            log_path,
        )

    try:
        current_release_info = _resolve_release_target(
            repo_root,
            upstream="",
            config=config,
            command_runner=command_runner,
            log=log,
            target_release=before_release_version,
        )
    except ReleaseMetadataError as exc:
        return _finish_check_result(
            _make_check_result(
                STATUS_ROLLBACK_TARGET_INVALID,
                f"Rollback check could not resolve the current release metadata. {exc.message}",
                repo_root=repo_root,
                branch=branch,
                head_sha=head_sha,
                log_path=log_path,
                operation=OPERATION_ROLLBACK,
                before_release_version=before_release_version,
            ),
            log,
            log_path,
        )

    if not current_release_info.rollback_version:
        return _finish_check_result(
            _make_check_result(
                STATUS_ROLLBACK_NOT_CONFIGURED,
                f"Current release {before_release_version} does not define a rollback version.",
                repo_root=repo_root,
                branch=branch,
                head_sha=head_sha,
                upstream_sha=current_release_info.sha,
                log_path=log_path,
                operation=OPERATION_ROLLBACK,
                before_release_version=before_release_version,
            ),
            log,
            log_path,
        )

    try:
        target_info = _resolve_release_target(
            repo_root,
            upstream="",
            config=config,
            command_runner=command_runner,
            log=log,
            target_release=current_release_info.rollback_version,
        )
    except ReleaseMetadataError as exc:
        return _finish_check_result(
            _make_check_result(
                STATUS_ROLLBACK_TARGET_INVALID,
                f"Rollback check could not resolve the rollback release target. {exc.message}",
                repo_root=repo_root,
                branch=branch,
                head_sha=head_sha,
                log_path=log_path,
                operation=OPERATION_ROLLBACK,
                before_release_version=before_release_version,
            ),
            log,
            log_path,
        )

    legacy_support_required = target_info.machine_data_contract is None
    return _finish_check_result(
        _make_check_result(
            STATUS_ROLLBACK_AVAILABLE,
            f"Rollback is available from {before_release_version} to {target_info.version}.",
            repo_root=repo_root,
            branch=branch,
            head_sha=head_sha,
            upstream_sha=target_info.sha,
            log_path=log_path,
            operation=OPERATION_ROLLBACK,
            before_release_version=before_release_version,
            after_release_version=target_info.version,
            legacy_support_required=legacy_support_required,
            **_release_fields(target_info),
        ),
        log,
        log_path,
    )


def run_rollback(
    config: UpdaterConfig,
    *,
    command_runner: CommandRunner = default_command_runner,
    launcher: Launcher = default_launcher,
    waiter: Waiter | None = None,
    progress_callback: ProgressCallback | None = None,
) -> UpdateResult:
    requested_root = Path(config.repo_root).resolve()
    log = _LogBuffer()
    log.add("LabCraft rollback started.")
    log.add(f"platform: {platform.platform()}")
    log.add(f"requested_repo_root: {requested_root}")

    log_path = Path(config.log_path).resolve() if config.log_path is not None else default_log_path(requested_root)

    _emit_progress(progress_callback, "starting", "Starting LabCraft rollback...", log_path=log_path)

    if config.wait_pid is not None:
        log.add(f"waiting_for_pid: {config.wait_pid}")
        _emit_progress(
            progress_callback,
            "waiting",
            "Waiting for LabCraft to close...",
            log_path=log_path,
        )
        wait_func = waiter or (lambda pid, timeout: wait_for_process_exit(pid, timeout, platform_name=config.platform_name))
        if not wait_func(int(config.wait_pid), float(config.wait_timeout_s)):
            result = _make_result(
                STATUS_WAIT_TIMEOUT,
                f"Timed out waiting for process {config.wait_pid} to exit.",
                repo_root=None,
                log_path=log_path,
                operation=OPERATION_ROLLBACK,
            )
            return _finish_failure_result(result, requested_root, config, log, launcher, log_path, progress_callback)

    _emit_progress(progress_callback, "checking_checkout", "Checking local checkout...", log_path=log_path)
    top_level = _run_git(requested_root, ["rev-parse", "--show-toplevel"], config.git_timeout_s, command_runner)
    _record_command(log, top_level, progress_callback)
    if top_level.returncode != 0 or not top_level.stdout.strip():
        result = _make_result(
            STATUS_NOT_GIT_REPO,
            "Rollback cannot continue because the selected path is not a Git checkout.",
            repo_root=None,
            log_path=log_path,
            operation=OPERATION_ROLLBACK,
        )
        return _finish_failure_result(result, requested_root, config, log, launcher, log_path, progress_callback)

    repo_root = Path(top_level.stdout.strip()).resolve()
    if config.log_path is None:
        log_path = default_log_path(repo_root)
    log.add(f"repo_root: {repo_root}")

    branch_result = _run_git(repo_root, ["branch", "--show-current"], config.git_timeout_s, command_runner)
    _record_command(log, branch_result, progress_callback)
    branch = branch_result.stdout.strip() if branch_result.returncode == 0 else ""

    before_result = _run_git(repo_root, ["rev-parse", "HEAD"], config.git_timeout_s, command_runner)
    _record_command(log, before_result, progress_callback)
    if before_result.returncode != 0 or not before_result.stdout.strip():
        result = _make_result(
            STATUS_ROLLBACK_FAILED,
            "Rollback cannot continue because the current commit could not be resolved.",
            repo_root=repo_root,
            branch=branch,
            log_path=log_path,
            operation=OPERATION_ROLLBACK,
        )
        return _finish_failure_result(result, repo_root, config, log, launcher, log_path, progress_callback)
    before_sha = before_result.stdout.strip()
    update_source = UPDATE_SOURCE_OFFLINE if config.offline_manifest_path is not None else UPDATE_SOURCE_ONLINE
    resolved_offline_manifest_path = (
        _resolve_offline_manifest_path(repo_root, config.offline_manifest_path)
        if config.offline_manifest_path is not None
        else None
    )

    _emit_progress(progress_callback, "checking_local_changes", "Checking local changes...", log_path=log_path)
    status_result = _run_git(repo_root, ["status", "--porcelain"], config.git_timeout_s, command_runner)
    _record_command(log, status_result, progress_callback)
    if status_result.returncode != 0:
        result = _make_result(
            STATUS_ROLLBACK_FAILED,
            "Rollback cannot continue because Git status failed. The current app version was not changed.",
            repo_root=repo_root,
            branch=branch,
            before_sha=before_sha,
            after_sha=before_sha,
            log_path=log_path,
            update_source=update_source,
            offline_manifest_path=resolved_offline_manifest_path,
            operation=OPERATION_ROLLBACK,
        )
        return _finish_failure_result(result, repo_root, config, log, launcher, log_path, progress_callback)
    if status_result.stdout.strip():
        result = _make_result(
            STATUS_DIRTY_WORKTREE,
            "Rollback cannot continue because this installation has local developer changes. The current app version was not changed.",
            repo_root=repo_root,
            branch=branch,
            before_sha=before_sha,
            after_sha=before_sha,
            log_path=log_path,
            update_source=update_source,
            offline_manifest_path=resolved_offline_manifest_path,
            operation=OPERATION_ROLLBACK,
        )
        return _finish_failure_result(result, repo_root, config, log, launcher, log_path, progress_callback)

    try:
        before_release_version = _read_worktree_release_version(repo_root)
    except ReleaseMetadataError as exc:
        result = _make_result(
            STATUS_ROLLBACK_TARGET_INVALID,
            f"Rollback cannot continue because the current release version could not be resolved. {exc.message}",
            repo_root=repo_root,
            branch=branch,
            before_sha=before_sha,
            after_sha=before_sha,
            log_path=log_path,
            update_source=update_source,
            offline_manifest_path=resolved_offline_manifest_path,
            operation=OPERATION_ROLLBACK,
        )
        return _finish_failure_result(result, repo_root, config, log, launcher, log_path, progress_callback)
    log.add(f"before_release_version: {before_release_version}")

    release_info: ReleaseTargetInfo | None = None
    offline_manifest_path = resolved_offline_manifest_path
    reset_ref = ""

    if config.offline_manifest_path is not None:
        _emit_progress(progress_callback, "validating_offline_bundle", "Validating offline rollback bundle...", log_path=log_path)
        try:
            offline_info = _prepare_offline_update_ref(
                repo_root,
                manifest_path=config.offline_manifest_path,
                branch=branch,
                config=config,
                log=log,
                command_runner=command_runner,
                progress_callback=progress_callback,
            )
            offline_manifest_path = offline_info.manifest_path
            release_info = offline_info.release_info
        except OfflineBundleError as exc:
            result = _make_result(
                STATUS_ROLLBACK_TARGET_INVALID,
                str(exc.message),
                repo_root=repo_root,
                branch=branch,
                before_sha=before_sha,
                after_sha=before_sha,
                log_path=log_path,
                update_source=UPDATE_SOURCE_OFFLINE,
                offline_manifest_path=resolved_offline_manifest_path,
                operation=OPERATION_ROLLBACK,
                before_release_version=before_release_version,
            )
            return _finish_failure_result(result, repo_root, config, log, launcher, log_path, progress_callback)
        if release_info is None:
            result = _make_result(
                STATUS_ROLLBACK_TARGET_INVALID,
                "Offline rollback requires a release-aware offline bundle.",
                repo_root=repo_root,
                branch=branch,
                before_sha=before_sha,
                after_sha=before_sha,
                log_path=log_path,
                update_source=UPDATE_SOURCE_OFFLINE,
                offline_manifest_path=offline_manifest_path,
                operation=OPERATION_ROLLBACK,
                before_release_version=before_release_version,
            )
            return _finish_failure_result(result, repo_root, config, log, launcher, log_path, progress_callback)
        reset_ref = _offline_update_target_ref()
    else:
        _emit_progress(progress_callback, "resolving_release", "Resolving rollback release target...", log_path=log_path)
        fetch_result = _run_git(repo_root, ["fetch", "--prune", "--tags"], config.git_timeout_s, command_runner)
        _record_command(log, fetch_result, progress_callback)
        if fetch_result.returncode != 0:
            result = _make_result(
                STATUS_ROLLBACK_TARGET_INVALID,
                "Rollback cannot continue because release tags could not be fetched. The current app version was not changed.",
                repo_root=repo_root,
                branch=branch,
                before_sha=before_sha,
                after_sha=before_sha,
                log_path=log_path,
                operation=OPERATION_ROLLBACK,
                before_release_version=before_release_version,
            )
            return _finish_failure_result(result, repo_root, config, log, launcher, log_path, progress_callback)

        try:
            current_release_info = _resolve_release_target(
                repo_root,
                upstream="",
                config=config,
                command_runner=command_runner,
                log=log,
                progress_callback=progress_callback,
                target_release=before_release_version,
            )
            if not current_release_info.rollback_version:
                raise ReleaseMetadataError(f"Current release {before_release_version} does not define rollback_version.")
            release_info = _resolve_release_target(
                repo_root,
                upstream="",
                config=config,
                command_runner=command_runner,
                log=log,
                progress_callback=progress_callback,
                target_release=current_release_info.rollback_version,
            )
        except ReleaseMetadataError as exc:
            result = _make_result(
                STATUS_ROLLBACK_TARGET_INVALID,
                f"Rollback cannot continue because the rollback release target is invalid. {exc.message}",
                repo_root=repo_root,
                branch=branch,
                before_sha=before_sha,
                after_sha=before_sha,
                log_path=log_path,
                operation=OPERATION_ROLLBACK,
                before_release_version=before_release_version,
            )
            return _finish_failure_result(result, repo_root, config, log, launcher, log_path, progress_callback)
        reset_ref = release_info.tag

    prepared = None
    if config.machine_data_required:
        try:
            _emit_progress(
                progress_callback,
                "protecting_machine_data",
                "Creating and verifying the external machine-data backup...",
                log_path=log_path,
            )
            prepared = _begin_machine_data_protection(
                config,
                repo_root=repo_root,
                before_release_version=before_release_version,
                before_sha=before_sha,
                target_info=release_info,
                operation=OPERATION_ROLLBACK,
                update_source=update_source,
            )
        except Exception as exc:
            code = str(getattr(exc, "code", "machine_data_protection_failed"))
            status = STATUS_LEGACY_SUPPORT_REQUIRED if code == "legacy_support_required" else STATUS_MACHINE_DATA_PROTECTION_FAILED
            result = _make_result(
                status,
                f"Rollback stopped before changing Git because machine-data protection failed ({code}): {exc}",
                repo_root=repo_root,
                branch=branch,
                before_sha=before_sha,
                after_sha=before_sha,
                log_path=log_path,
                update_source=update_source,
                offline_manifest_path=offline_manifest_path,
                operation=OPERATION_ROLLBACK,
                before_release_version=before_release_version,
                relaunch_authorized=False,
                safe_to_reopen_current=True,
                **_release_fields(release_info),
            )
            return _finish_failure_result(result, repo_root, config, log, launcher, log_path, progress_callback)

    enforce_execution_floor, refusal = _execution_data_install_preflight(
        config, repo_root=repo_root, target_info=release_info, before_sha=before_sha,
        before_release_version=before_release_version, operation=OPERATION_ROLLBACK,
        update_source=update_source, offline_manifest_path=offline_manifest_path,
        log_path=log_path, command_runner=command_runner, log=log,
        progress_callback=progress_callback, prepared=prepared,
    )
    if refusal is not None:
        return _finish_failure_result(refusal, repo_root, config, log, launcher, log_path, progress_callback)
    if enforce_execution_floor:
        reset_ref = release_info.sha
    _emit_progress(
        progress_callback,
        "applying_rollback",
        f"Rolling back LabCraft to {release_info.version}...",
        log_path=log_path,
    )
    reset_result = _run_git(repo_root, ["reset", "--hard", reset_ref], config.git_timeout_s, command_runner)
    _record_command(log, reset_result, progress_callback)
    if reset_result.returncode != 0:
        checkout_unchanged = True
        observed_head = before_sha
        if prepared is not None:
            checkout_unchanged, observed_head = _checkout_is_unchanged_after_failed_git(
                repo_root,
                before_sha=before_sha,
                config=config,
                command_runner=command_runner,
                log=log,
                progress_callback=progress_callback,
            )
        evidence_path = None
        update_id = ""
        if prepared is not None:
            update_id = prepared.update_id
            evidence_path = prepared.fail(
                f"git reset --hard {reset_ref} failed; checkout unchanged={checkout_unchanged}.",
                recovery_required=not checkout_unchanged,
            )
            prepared.close()
        result = _make_result(
            STATUS_RECOVERY_REQUIRED if prepared is not None and not checkout_unchanged else STATUS_ROLLBACK_FAILED,
            (
                f"Rollback cannot continue because git reset --hard {reset_ref} failed. The current checkout was revalidated unchanged."
                if checkout_unchanged
                else f"Rollback failed while changing Git and the checkout could not be proven unchanged; recovery is required."
            ),
            repo_root=repo_root,
            branch=branch,
            before_sha=before_sha,
            after_sha=observed_head,
            log_path=log_path,
            update_source=update_source,
            offline_manifest_path=offline_manifest_path,
            operation=OPERATION_ROLLBACK,
            before_release_version=before_release_version,
            relaunch_authorized=False if prepared is not None else True,
            safe_to_reopen_current=checkout_unchanged,
            machine_data_update_id=update_id,
            machine_data_evidence_path=evidence_path,
            **_release_fields(release_info),
        )
        return _finish_failure_result(result, repo_root, config, log, launcher, log_path, progress_callback)

    after_result = _run_git(repo_root, ["rev-parse", "HEAD"], config.git_timeout_s, command_runner)
    _record_command(log, after_result, progress_callback)
    if after_result.returncode != 0 or not after_result.stdout.strip():
        evidence_path = None
        update_id = ""
        if prepared is not None:
            update_id = prepared.update_id
            try:
                evidence_path = prepared.fail(
                    "Git changed the checkout but the resulting commit could not be resolved.",
                    recovery_required=True,
                )
            finally:
                prepared.close()
        result = _make_result(
            STATUS_ROLLBACK_FAILED,
            "Rollback completed, but the resulting commit could not be resolved.",
            repo_root=repo_root,
            branch=branch,
            before_sha=before_sha,
            log_path=log_path,
            update_source=update_source,
            offline_manifest_path=offline_manifest_path,
            operation=OPERATION_ROLLBACK,
            before_release_version=before_release_version,
            relaunch_authorized=False if prepared is not None else True,
            safe_to_reopen_current=False if prepared is not None else True,
            machine_data_update_id=update_id,
            machine_data_evidence_path=evidence_path,
            **_release_fields(release_info),
        )
        return _finish_failure_result(result, repo_root, config, log, launcher, log_path, progress_callback)
    after_sha = after_result.stdout.strip()
    evidence_path = None
    update_id = prepared.update_id if prepared is not None else ""
    if prepared is not None:
        try:
            prepared.record_git_result(
                before_commit=before_sha,
                after_commit=after_sha,
                command=("git", "reset", "--hard", reset_ref),
            )
            prepared.verify_after()
            if release_info.machine_data_contract is None:
                from MachineDataCompatibility import compare_legacy_session

                if not compare_legacy_session(prepared.paths).unchanged:
                    raise RuntimeError("The activated legacy compatibility export changed during rollback.")
            evidence_path = prepared.authorize_relaunch()
        except Exception as exc:
            try:
                evidence_path = prepared.fail(str(exc), recovery_required=True)
            finally:
                prepared.close()
            result = _make_result(
                STATUS_RECOVERY_REQUIRED,
                f"The rollback changed the app revision, but post-verification did not authorize relaunch: {exc}",
                repo_root=repo_root,
                branch=branch,
                before_sha=before_sha,
                after_sha=after_sha,
                log_path=log_path,
                update_source=update_source,
                offline_manifest_path=offline_manifest_path,
                operation=OPERATION_ROLLBACK,
                before_release_version=before_release_version,
                after_release_version=release_info.version,
                relaunch_authorized=False,
                safe_to_reopen_current=False,
                machine_data_update_id=update_id,
                machine_data_evidence_path=evidence_path,
                **_release_fields(release_info),
            )
            return _finish_failure_result(result, repo_root, config, log, launcher, log_path, progress_callback)
        prepared.close()
    if after_sha.lower() != release_info.sha.lower():
        result = _make_result(
            STATUS_ROLLBACK_FAILED,
            "Rollback completed, but HEAD does not match the verified rollback release target.",
            repo_root=repo_root,
            branch=branch,
            before_sha=before_sha,
            after_sha=after_sha,
            log_path=log_path,
            update_source=update_source,
            offline_manifest_path=offline_manifest_path,
            operation=OPERATION_ROLLBACK,
            before_release_version=before_release_version,
            relaunch_authorized=False if prepared is not None else True,
            safe_to_reopen_current=False if prepared is not None else True,
            machine_data_update_id=update_id,
            machine_data_evidence_path=evidence_path,
            **_release_fields(release_info),
        )
        return _finish_failure_result(result, repo_root, config, log, launcher, log_path, progress_callback)

    status = STATUS_ALREADY_CURRENT if after_sha == before_sha else STATUS_ROLLED_BACK
    message = (
        f"LabCraft is already at rollback release {release_info.version}."
        if status == STATUS_ALREADY_CURRENT
        else f"LabCraft was rolled back from {before_release_version} to {release_info.version}."
    )
    result = _make_result(
        status,
        message,
        repo_root=repo_root,
        branch=branch,
        before_sha=before_sha,
        after_sha=after_sha,
        log_path=log_path,
        update_source=update_source,
        offline_manifest_path=offline_manifest_path,
        operation=OPERATION_ROLLBACK,
        before_release_version=before_release_version,
        after_release_version=release_info.version,
        relaunch_authorized=True,
        safe_to_reopen_current=True,
        machine_data_update_id=update_id,
        machine_data_evidence_path=evidence_path,
        **_release_fields(release_info),
    )
    _maybe_write_latest_update_result(config, result, repo_root, command_runner)

    if not config.no_relaunch:
        relaunch_error = _attempt_relaunch(
            config,
            repo_root,
            log,
            launcher,
            context="rollback_success",
            progress_callback=progress_callback,
        )
        if relaunch_error:
            result = _make_result(
                STATUS_RELAUNCH_FAILED,
                f"Rollback succeeded, but LabCraft could not be relaunched: {relaunch_error}",
                repo_root=repo_root,
                branch=branch,
                before_sha=before_sha,
                after_sha=after_sha,
                log_path=log_path,
                update_source=update_source,
                offline_manifest_path=offline_manifest_path,
                operation=OPERATION_ROLLBACK,
                before_release_version=before_release_version,
                after_release_version=release_info.version,
                relaunch_authorized=result.relaunch_authorized,
                safe_to_reopen_current=result.safe_to_reopen_current,
                machine_data_update_id=result.machine_data_update_id,
                machine_data_evidence_path=result.machine_data_evidence_path,
                **_release_fields(release_info),
            )
            log.add(f"status: {result.status}")
            log.add(result.message)
            log.write(log_path)
            _emit_progress(
                progress_callback,
                "failed",
                result.message,
                result=result,
                log_path=log_path,
            )
            return result
    else:
        log.add("relaunch skipped by --no-relaunch.")

    log.add(f"status: {result.status}")
    log.add(result.message)
    log.write(log_path)
    _emit_progress(progress_callback, "complete", result.message, result=result, log_path=log_path)
    return result


def run_update(
    config: UpdaterConfig,
    *,
    command_runner: CommandRunner = default_command_runner,
    launcher: Launcher = default_launcher,
    waiter: Waiter | None = None,
    progress_callback: ProgressCallback | None = None,
) -> UpdateResult:
    requested_root = Path(config.repo_root).resolve()
    log = _LogBuffer()
    log.add("LabCraft updater started.")
    log.add(f"platform: {platform.platform()}")
    log.add(f"requested_repo_root: {requested_root}")
    if config.recover_rc2_source_binding:
        log.add("source_binding_recovery: rc2_short_commit")
        log.add(f"support_operator: {config.support_operator}")
        log.add(f"support_reason: {config.support_reason}")
        log.add(f"support_reference: {config.support_reference}")

    log_path = Path(config.log_path).resolve() if config.log_path is not None else default_log_path(requested_root)

    _emit_progress(progress_callback, "starting", "Starting LabCraft updater...", log_path=log_path)

    if config.wait_pid is not None:
        log.add(f"waiting_for_pid: {config.wait_pid}")
        _emit_progress(
            progress_callback,
            "waiting",
            "Waiting for LabCraft to close...",
            log_path=log_path,
        )
        wait_func = waiter or (lambda pid, timeout: wait_for_process_exit(pid, timeout, platform_name=config.platform_name))
        if not wait_func(int(config.wait_pid), float(config.wait_timeout_s)):
            result = _make_result(
                STATUS_WAIT_TIMEOUT,
                f"Timed out waiting for process {config.wait_pid} to exit.",
                repo_root=None,
                log_path=log_path,
            )
            return _finish_failure_result(result, requested_root, config, log, launcher, log_path, progress_callback)

    _emit_progress(progress_callback, "checking_checkout", "Checking local checkout...", log_path=log_path)
    top_level = _run_git(requested_root, ["rev-parse", "--show-toplevel"], config.git_timeout_s, command_runner)
    _record_command(log, top_level, progress_callback)
    if top_level.returncode != 0 or not top_level.stdout.strip():
        result = _make_result(
            STATUS_NOT_GIT_REPO,
            "Update cannot continue because the selected path is not a Git checkout.",
            repo_root=None,
            log_path=log_path,
        )
        return _finish_failure_result(result, requested_root, config, log, launcher, log_path, progress_callback)

    repo_root = Path(top_level.stdout.strip()).resolve()
    if config.log_path is None:
        log_path = default_log_path(repo_root)
    log.add(f"repo_root: {repo_root}")
    _emit_progress(progress_callback, "checking_for_updates", "Checking for updates...", log_path=log_path)

    branch_result = _run_git(repo_root, ["branch", "--show-current"], config.git_timeout_s, command_runner)
    _record_command(log, branch_result, progress_callback)
    branch = branch_result.stdout.strip() if branch_result.returncode == 0 else ""

    before_result = _run_git(repo_root, ["rev-parse", "HEAD"], config.git_timeout_s, command_runner)
    _record_command(log, before_result, progress_callback)
    if before_result.returncode != 0 or not before_result.stdout.strip():
        result = _make_result(
            STATUS_GIT_PULL_FAILED,
            "Update cannot continue because the current commit could not be resolved.",
            repo_root=repo_root,
            branch=branch,
            log_path=log_path,
        )
        return _finish_failure_result(result, repo_root, config, log, launcher, log_path, progress_callback)
    before_sha = before_result.stdout.strip()
    update_source = UPDATE_SOURCE_OFFLINE if config.offline_manifest_path is not None else UPDATE_SOURCE_ONLINE
    resolved_offline_manifest_path = (
        _resolve_offline_manifest_path(repo_root, config.offline_manifest_path)
        if config.offline_manifest_path is not None
        else None
    )
    release_info: ReleaseTargetInfo | None = None

    _emit_progress(progress_callback, "checking_local_changes", "Checking local changes...", log_path=log_path)
    status_result = _run_git(repo_root, ["status", "--porcelain"], config.git_timeout_s, command_runner)
    _record_command(log, status_result, progress_callback)
    if status_result.returncode != 0:
        result = _make_result(
            STATUS_GIT_PULL_FAILED,
            "Update cannot continue because Git status failed.",
            repo_root=repo_root,
            branch=branch,
            before_sha=before_sha,
            log_path=log_path,
            update_source=update_source,
            offline_manifest_path=resolved_offline_manifest_path,
        )
        return _finish_failure_result(result, repo_root, config, log, launcher, log_path, progress_callback)
    if status_result.stdout.strip():
        result = _make_result(
            STATUS_DIRTY_WORKTREE,
            "Update cannot continue because this installation has local developer changes. The current app version was not changed.",
            repo_root=repo_root,
            branch=branch,
            before_sha=before_sha,
            after_sha=before_sha,
            log_path=log_path,
            update_source=update_source,
            offline_manifest_path=resolved_offline_manifest_path,
        )
        return _finish_failure_result(result, repo_root, config, log, launcher, log_path, progress_callback)

    offline_manifest_path = resolved_offline_manifest_path
    if config.offline_manifest_path is not None:
        _emit_progress(progress_callback, "validating_offline_bundle", "Validating offline update bundle...", log_path=log_path)
        try:
            offline_info = _prepare_offline_update_ref(
                repo_root,
                manifest_path=config.offline_manifest_path,
                branch=branch,
                config=config,
                log=log,
                command_runner=command_runner,
                progress_callback=progress_callback,
            )
            offline_manifest_path = offline_info.manifest_path
            release_info = offline_info.release_info
        except OfflineBundleError as exc:
            result = _make_result(
                STATUS_OFFLINE_BUNDLE_INVALID,
                str(exc.message),
                repo_root=repo_root,
                branch=branch,
                before_sha=before_sha,
                after_sha=before_sha,
                log_path=log_path,
                update_source=UPDATE_SOURCE_OFFLINE,
                offline_manifest_path=resolved_offline_manifest_path,
            )
            return _finish_failure_result(result, repo_root, config, log, launcher, log_path, progress_callback)

        merge_ref = _offline_update_target_ref()
    else:
        channel_label = _release_channel_label(config.release_channel)
        _emit_progress(progress_callback, "resolving_release", f"Resolving {channel_label} release target...", log_path=log_path)
        upstream_result = _run_git(repo_root, ["rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}"], config.git_timeout_s, command_runner)
        _record_command(log, upstream_result, progress_callback)
        if upstream_result.returncode != 0 or not upstream_result.stdout.strip():
            result = _make_result(
                STATUS_GIT_PULL_FAILED,
                "Update cannot continue because this checkout does not have an upstream branch. The current app version was not changed.",
                repo_root=repo_root,
                branch=branch,
                before_sha=before_sha,
                after_sha=before_sha,
                log_path=log_path,
            )
            return _finish_failure_result(result, repo_root, config, log, launcher, log_path, progress_callback)
        upstream = upstream_result.stdout.strip()

        fetch_result = _run_git(repo_root, ["fetch", "--prune", "--tags"], config.git_timeout_s, command_runner)
        _record_command(log, fetch_result, progress_callback)
        if fetch_result.returncode != 0:
            result = _make_result(
                STATUS_GIT_PULL_FAILED,
                "Update cannot continue because the remote repository could not be fetched. The current app version was not changed.",
                repo_root=repo_root,
                branch=branch,
                before_sha=before_sha,
                after_sha=before_sha,
                log_path=log_path,
            )
            return _finish_failure_result(result, repo_root, config, log, launcher, log_path, progress_callback)

        try:
            release_info = _resolve_release_target(
                repo_root,
                upstream=upstream,
                config=config,
                command_runner=command_runner,
                log=log,
                progress_callback=progress_callback,
                target_release=config.target_release,
            )
        except ReleaseMetadataError as exc:
            result = _make_result(
                STATUS_GIT_PULL_FAILED,
                f"Update cannot continue because the {channel_label} release metadata could not be resolved. {exc.message} The current app version was not changed.",
                repo_root=repo_root,
                branch=branch,
                before_sha=before_sha,
                after_sha=before_sha,
                log_path=log_path,
            )
            return _finish_failure_result(result, repo_root, config, log, launcher, log_path, progress_callback)

        merge_ref = release_info.tag

    prepared = None
    before_release_version = ""
    if config.machine_data_required:
        try:
            before_release_version = _read_worktree_release_version(repo_root)
            _emit_progress(
                progress_callback,
                "protecting_machine_data",
                "Creating and verifying the external machine-data backup...",
                log_path=log_path,
            )
            prepared = _begin_machine_data_protection(
                config,
                repo_root=repo_root,
                before_release_version=before_release_version,
                before_sha=before_sha,
                target_info=release_info,
                operation=OPERATION_UPDATE,
                update_source=update_source,
            )
        except Exception as exc:
            code = str(getattr(exc, "code", "machine_data_protection_failed"))
            status = STATUS_LEGACY_SUPPORT_REQUIRED if code == "legacy_support_required" else STATUS_MACHINE_DATA_PROTECTION_FAILED
            result = _make_result(
                status,
                f"Update stopped before changing Git because machine-data protection failed ({code}): {exc}",
                repo_root=repo_root,
                branch=branch,
                before_sha=before_sha,
                after_sha=before_sha,
                log_path=log_path,
                update_source=update_source,
                offline_manifest_path=offline_manifest_path,
                operation=OPERATION_UPDATE,
                before_release_version=before_release_version,
                relaunch_authorized=False,
                safe_to_reopen_current=True,
                **_release_fields(release_info),
            )
            return _finish_failure_result(result, repo_root, config, log, launcher, log_path, progress_callback)

    enforce_execution_floor, refusal = _execution_data_install_preflight(
        config, repo_root=repo_root, target_info=release_info, before_sha=before_sha,
        before_release_version=before_release_version, operation=OPERATION_UPDATE,
        update_source=update_source, offline_manifest_path=offline_manifest_path,
        log_path=log_path, command_runner=command_runner, log=log,
        progress_callback=progress_callback, prepared=prepared,
    )
    if refusal is not None:
        return _finish_failure_result(refusal, repo_root, config, log, launcher, log_path, progress_callback)
    if enforce_execution_floor:
        merge_ref = release_info.sha
    _emit_progress(
        progress_callback,
        "applying_update",
        "Applying offline update..." if update_source == UPDATE_SOURCE_OFFLINE else f"Applying LabCraft {release_info.version}...",
        log_path=log_path,
    )
    merge_result = _run_git(repo_root, ["merge", "--ff-only", merge_ref], config.git_timeout_s, command_runner)
    _record_command(log, merge_result, progress_callback)
    if merge_result.returncode != 0:
        checkout_unchanged = True
        observed_head = before_sha
        if prepared is not None:
            checkout_unchanged, observed_head = _checkout_is_unchanged_after_failed_git(
                repo_root,
                before_sha=before_sha,
                config=config,
                command_runner=command_runner,
                log=log,
                progress_callback=progress_callback,
            )
        evidence_path = None
        update_id = ""
        if prepared is not None:
            evidence_path = prepared.fail(
                f"git merge --ff-only {merge_ref} failed; checkout unchanged={checkout_unchanged}.",
                recovery_required=not checkout_unchanged,
            )
            update_id = prepared.update_id
            prepared.close()
        result = _make_result(
            (
                STATUS_RECOVERY_REQUIRED
                if prepared is not None and not checkout_unchanged
                else STATUS_OFFLINE_UPDATE_FAILED
                if update_source == UPDATE_SOURCE_OFFLINE
                else STATUS_GIT_PULL_FAILED
            ),
            (
                f"Update cannot continue because git merge --ff-only {merge_ref} failed. The current checkout was revalidated unchanged."
                if checkout_unchanged
                else "Update failed while changing Git and the checkout could not be proven unchanged; recovery is required."
            ),
            repo_root=repo_root,
            branch=branch,
            before_sha=before_sha,
            after_sha=observed_head,
            log_path=log_path,
            update_source=update_source,
            offline_manifest_path=offline_manifest_path,
            operation=OPERATION_UPDATE,
            before_release_version=before_release_version,
            relaunch_authorized=False if prepared is not None else True,
            safe_to_reopen_current=checkout_unchanged,
            machine_data_update_id=update_id,
            machine_data_evidence_path=evidence_path,
            **_release_fields(release_info),
        )
        return _finish_failure_result(result, repo_root, config, log, launcher, log_path, progress_callback)

    evidence_path = None
    update_id = prepared.update_id if prepared is not None else ""
    after_result = _run_git(repo_root, ["rev-parse", "HEAD"], config.git_timeout_s, command_runner)
    _record_command(log, after_result, progress_callback)
    if after_result.returncode != 0 or not after_result.stdout.strip():
        if prepared is not None:
            try:
                evidence_path = prepared.fail(
                    "Git changed the checkout but the resulting commit could not be resolved.",
                    recovery_required=True,
                )
            finally:
                prepared.close()
        result = _make_result(
            STATUS_OFFLINE_UPDATE_FAILED if update_source == UPDATE_SOURCE_OFFLINE else STATUS_GIT_PULL_FAILED,
            "Update completed, but the resulting commit could not be resolved.",
            repo_root=repo_root,
            branch=branch,
            before_sha=before_sha,
            log_path=log_path,
            update_source=update_source,
            offline_manifest_path=offline_manifest_path,
            operation=OPERATION_UPDATE,
            before_release_version=before_release_version,
            relaunch_authorized=False if prepared is not None else True,
            safe_to_reopen_current=False if prepared is not None else True,
            machine_data_update_id=update_id,
            machine_data_evidence_path=evidence_path,
            **_release_fields(release_info),
        )
        return _finish_failure_result(result, repo_root, config, log, launcher, log_path, progress_callback)
    after_sha = after_result.stdout.strip()

    evidence_path = None
    update_id = ""
    if prepared is not None:
        update_id = prepared.update_id
        try:
            prepared.record_git_result(
                before_commit=before_sha,
                after_commit=after_sha,
                command=("git", "merge", "--ff-only", merge_ref),
            )
            prepared.verify_after()
            if prepared.target.machine_data_contract["transition"] != "none":
                _emit_progress(
                    progress_callback,
                    "schema_transition_recovery",
                    "Running the declared hardware-free machine-data transition...",
                    log_path=log_path,
                )
                from MachineDataSchemaTransition import complete_prepared_schema_transition

                evidence_path = complete_prepared_schema_transition(prepared)
            else:
                evidence_path = prepared.authorize_relaunch()
        except Exception as exc:
            try:
                evidence_path = prepared.fail(str(exc), recovery_required=True)
            finally:
                prepared.close()
            result = _make_result(
                STATUS_RECOVERY_REQUIRED,
                f"The app revision changed, but machine-data post-verification did not authorize relaunch: {exc}",
                repo_root=repo_root,
                branch=branch,
                before_sha=before_sha,
                after_sha=after_sha,
                log_path=log_path,
                update_source=update_source,
                offline_manifest_path=offline_manifest_path,
                operation=OPERATION_UPDATE,
                before_release_version=before_release_version,
                after_release_version=release_info.version,
                relaunch_authorized=False,
                safe_to_reopen_current=False,
                machine_data_update_id=update_id,
                machine_data_evidence_path=evidence_path,
                **_release_fields(release_info),
            )
            return _finish_failure_result(result, repo_root, config, log, launcher, log_path, progress_callback)
        prepared.close()

    status = STATUS_ALREADY_CURRENT if after_sha == before_sha else STATUS_UPDATED
    message = "LabCraft is already current." if status == STATUS_ALREADY_CURRENT else "LabCraft was updated successfully."

    result = _make_result(
        status,
        message,
        repo_root=repo_root,
        branch=branch,
        before_sha=before_sha,
        after_sha=after_sha,
        log_path=log_path,
        update_source=update_source,
        offline_manifest_path=offline_manifest_path,
        operation=OPERATION_UPDATE,
        before_release_version=before_release_version,
        after_release_version=release_info.version if release_info is not None else "",
        relaunch_authorized=True,
        safe_to_reopen_current=True,
        machine_data_update_id=update_id,
        machine_data_evidence_path=evidence_path,
        **_release_fields(release_info),
    )
    _maybe_write_latest_update_result(config, result, repo_root, command_runner)

    if not config.no_relaunch:
        relaunch_error = _attempt_relaunch(
            config,
            repo_root,
            log,
            launcher,
            context="success",
            progress_callback=progress_callback,
        )
        if relaunch_error:
            result = _make_result(
                STATUS_RELAUNCH_FAILED,
                f"Update succeeded, but LabCraft could not be relaunched: {relaunch_error}",
                repo_root=repo_root,
                branch=branch,
                before_sha=before_sha,
                after_sha=after_sha,
                log_path=log_path,
                update_source=update_source,
                offline_manifest_path=offline_manifest_path,
                operation=OPERATION_UPDATE,
                before_release_version=before_release_version,
                after_release_version=release_info.version if release_info is not None else "",
                relaunch_authorized=result.relaunch_authorized,
                safe_to_reopen_current=result.safe_to_reopen_current,
                machine_data_update_id=result.machine_data_update_id,
                machine_data_evidence_path=result.machine_data_evidence_path,
                **_release_fields(release_info),
            )
            log.add(f"status: {result.status}")
            log.add(result.message)
            log.write(log_path)
            _emit_progress(
                progress_callback,
                "failed",
                result.message,
                result=result,
                log_path=log_path,
            )
            return result
    else:
        log.add("relaunch skipped by --no-relaunch.")

    log.add(f"status: {result.status}")
    log.add(result.message)
    log.write(log_path)
    _emit_progress(progress_callback, "complete", result.message, result=result, log_path=log_path)
    return result


def _finish_failure_result(
    result: UpdateResult,
    launch_root: Path,
    config: UpdaterConfig,
    log: _LogBuffer,
    launcher: Launcher,
    log_path: Path,
    progress_callback: ProgressCallback | None = None,
) -> UpdateResult:
    final_result = result
    if config.relaunch_on_failure and result.safe_to_reopen_current:
        log.add(f"failure_status: {result.status}")
        relaunch_error = _attempt_relaunch(
            config,
            launch_root,
            log,
            launcher,
            context="failure",
            progress_callback=progress_callback,
        )
        if relaunch_error:
            final_result = _make_result(
                STATUS_RELAUNCH_FAILED,
                f"{result.message} Also, LabCraft could not be relaunched: {relaunch_error}",
                repo_root=result.repo_root,
                branch=result.branch,
                before_sha=result.before_sha,
                after_sha=result.after_sha,
                log_path=log_path,
                update_source=result.update_source,
                offline_manifest_path=result.offline_manifest_path,
                target_release_version=result.target_release_version,
                target_release_tag=result.target_release_tag,
                target_release_sha=result.target_release_sha,
                release_summary=result.release_summary,
                release_notes=result.release_notes,
                rollback_version=result.rollback_version,
                operation=result.operation,
                before_release_version=result.before_release_version,
                after_release_version=result.after_release_version,
                relaunch_authorized=result.relaunch_authorized,
                safe_to_reopen_current=result.safe_to_reopen_current,
                machine_data_update_id=result.machine_data_update_id,
                machine_data_evidence_path=result.machine_data_evidence_path,
                release_manifest_sha256=result.release_manifest_sha256,
                machine_data_contract=result.machine_data_contract,
                requires_firmware=result.requires_firmware,
            )

    log.add(f"status: {final_result.status}")
    log.add(final_result.message)
    _maybe_write_latest_update_result(config, final_result, launch_root, command_runner=default_command_runner)
    log.write(log_path)
    _emit_progress(
        progress_callback,
        "failed",
        final_result.message,
        result=final_result,
        log_path=log_path,
    )
    return final_result


def parse_args(argv: Sequence[str] | None = None) -> UpdaterConfig:
    parser = argparse.ArgumentParser(description="Update the LabCraft app checkout and optionally relaunch it.")
    parser.add_argument("--repo-root", default=".", help="Repository root or any path inside the repository.")
    parser.add_argument("--wait-pid", type=int, default=None, help="Process ID to wait for before updating.")
    parser.add_argument("--wait-timeout-s", type=float, default=DEFAULT_WAIT_TIMEOUT_S, help="Seconds to wait for --wait-pid.")
    parser.add_argument("--python", dest="python_path", default=None, help="Python interpreter to use when relaunching.")
    parser.add_argument("--app", default=str(DEFAULT_APP_PATH), help="App entrypoint to relaunch.")
    parser.add_argument("--no-relaunch", action="store_true", help="Run the update without relaunching the app.")
    parser.add_argument(
        "--relaunch-on-failure",
        action="store_true",
        help="Relaunch the current app if the update cannot complete.",
    )
    parser.add_argument("--gui", action="store_true", help="Show the operator updater window.")
    parser.add_argument("--record-result", action="store_true", help="Write latest update result for the relaunched app.")
    parser.add_argument("--latest-result-path", default=None, help="Optional path for the latest update result JSON.")
    parser.add_argument("--git-timeout-s", type=float, default=DEFAULT_GIT_TIMEOUT_S, help="Timeout for each Git command.")
    parser.add_argument("--log-path", default=None, help="Optional updater log path.")
    parser.add_argument("--offline-manifest", default=None, help="Manifest JSON for an offline update bundle.")
    parser.add_argument("--target-release", default=None, help="Specific release version to apply, e.g. v1.1.2.")
    parser.add_argument(
        "--release-channel",
        choices=RELEASE_CHANNELS,
        default=RELEASE_CHANNEL_STABLE,
        help="Release channel to use when resolving latest.json without --target-release.",
    )
    parser.add_argument("--rollback", action="store_true", help="Support-only rollback to a verified release target.")
    parser.add_argument("--machine-data-root", default=None, help="Authorized external machine-data root.")
    parser.add_argument("--machine-uuid", default="")
    parser.add_argument("--machine-id", default="")
    parser.add_argument("--activation-id", default="")
    parser.add_argument("--migration-id", default="")
    parser.add_argument("--active-pointer-sha256", default="")
    parser.add_argument("--source-app-version", default="")
    parser.add_argument("--source-commit", default="")
    parser.add_argument("--update-request-id", default="")
    parser.add_argument("--allow-legacy-rollback", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--support-operator", default="", help=argparse.SUPPRESS)
    parser.add_argument("--support-reason", default="", help=argparse.SUPPRESS)
    parser.add_argument("--support-reference", default="", help=argparse.SUPPRESS)
    parser.add_argument("--machine-id-confirmation", default="", help=argparse.SUPPRESS)
    parser.add_argument("--firmware-attestation", default="", help=argparse.SUPPRESS)
    parser.add_argument("--recover-rc2-source-binding", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)

    return UpdaterConfig(
        repo_root=Path(args.repo_root),
        wait_pid=args.wait_pid,
        wait_timeout_s=float(args.wait_timeout_s),
        python_path=Path(args.python_path) if args.python_path else None,
        app_path=Path(args.app),
        no_relaunch=bool(args.no_relaunch),
        relaunch_on_failure=bool(args.relaunch_on_failure),
        gui=bool(args.gui),
        record_result=bool(args.record_result),
        latest_result_path=Path(args.latest_result_path) if args.latest_result_path else None,
        git_timeout_s=float(args.git_timeout_s),
        log_path=Path(args.log_path) if args.log_path else None,
        offline_manifest_path=Path(args.offline_manifest) if args.offline_manifest else None,
        target_release=str(args.target_release).strip() if args.target_release else None,
        release_channel=str(args.release_channel).strip() if args.release_channel else RELEASE_CHANNEL_STABLE,
        rollback=bool(args.rollback),
        machine_data_required=True,
        machine_data_root=Path(args.machine_data_root) if args.machine_data_root else None,
        machine_uuid=str(args.machine_uuid).strip(),
        machine_id=str(args.machine_id).strip(),
        activation_id=str(args.activation_id).strip(),
        migration_id=str(args.migration_id).strip(),
        active_pointer_sha256=str(args.active_pointer_sha256).strip(),
        source_app_version=str(args.source_app_version).strip(),
        source_commit=str(args.source_commit).strip(),
        update_request_id=str(args.update_request_id).strip(),
        allow_legacy_rollback=bool(args.allow_legacy_rollback),
        support_operator=str(args.support_operator).strip(),
        support_reason=str(args.support_reason).strip(),
        support_reference=str(args.support_reference).strip(),
        machine_id_confirmation=str(args.machine_id_confirmation).strip(),
        firmware_attestation=str(args.firmware_attestation).strip(),
        recover_rc2_source_binding=bool(args.recover_rc2_source_binding),
    )


def run_deferred_launch(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Wait for a process to exit, then launch LabCraft detached.")
    parser.add_argument("--wait-pid", type=int, required=True)
    parser.add_argument("--wait-timeout-s", type=float, default=DEFAULT_DEFERRED_LAUNCH_WAIT_TIMEOUT_S)
    parser.add_argument("--cwd", required=True)
    parser.add_argument("command", nargs=argparse.REMAINDER)
    args = parser.parse_args(argv)

    command = [str(part) for part in args.command]
    if command and command[0] == "--":
        command = command[1:]
    if not command:
        parser.error("a launch command is required after --")

    wait_for_process_exit(int(args.wait_pid), float(args.wait_timeout_s))
    try:
        detached_process_launcher(command, Path(args.cwd))
    except Exception as exc:
        print(f"Could not launch LabCraft: {exc}", file=sys.stderr)
        return EXIT_CODES[STATUS_RELAUNCH_FAILED]
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] == DEFERRED_LAUNCH_ARG:
        # The relaunched application acquires its own shared lifetime guard.
        return run_deferred_launch(argv[1:])

    config = parse_args(argv)
    if __package__:
        from .pi_hil_session import HilMachineBusy, hil_production_guard
    else:
        from pi_hil_session import HilMachineBusy, hil_production_guard
    try:
        with hil_production_guard(config.repo_root):
            return run_configured_updater(config)
    except HilMachineBusy as exc:
        print(str(exc), file=sys.stderr)
        return EXIT_CODES[STATUS_RECOVERY_REQUIRED]


def run_configured_updater(config: UpdaterConfig) -> int:
    if config.recover_rc2_source_binding:
        try:
            config = prepare_rc2_source_binding_recovery(config)
        except (SourceBindingRecoveryError, ReleaseMetadataError) as exc:
            print(f"rc.2 source-binding recovery stopped before update: {exc}", file=sys.stderr)
            return EXIT_CODES[STATUS_MACHINE_DATA_PROTECTION_FAILED]
    if config.gui:
        sanitize_qt_environment_for_gui()
        try:
            repo_parent = Path(__file__).resolve().parents[1]
            if str(repo_parent) not in sys.path:
                sys.path.insert(0, str(repo_parent))
            from tools import update_window

            return int(update_window.run_gui(config))
        except ImportError as exc:
            operation_label = "rollback" if config.rollback else "update"
            print(f"Could not start updater window, falling back to headless {operation_label}: {exc}", file=sys.stderr)

    result = run_rollback(config) if config.rollback else run_update(config)
    print(result.message)
    print(f"Status: {result.status}")
    if result.operation:
        print(f"Operation: {result.operation}")
    if result.branch:
        print(f"Branch: {result.branch}")
    if result.update_source:
        print(f"Source: {result.update_source}")
    if result.offline_manifest_path is not None:
        print(f"Offline manifest: {result.offline_manifest_path}")
    if result.before_release_version:
        print(f"Before release: {result.before_release_version}")
    if result.after_release_version:
        print(f"After release: {result.after_release_version}")
    if result.before_sha:
        print(f"Before: {result.before_sha}")
    if result.after_sha:
        print(f"After: {result.after_sha}")
    if result.log_path is not None:
        print(f"Log: {result.log_path}")
    return int(result.returncode)


if __name__ == "__main__":
    raise SystemExit(main())
