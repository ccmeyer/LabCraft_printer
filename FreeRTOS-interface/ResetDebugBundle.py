from __future__ import annotations

import json
import os
import platform
import re
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from HostBlackBoxLog import MAX_SNAPSHOT_BYTES

SCHEMA_VERSION = "reset_debug_bundle_v2"


class ResetDebugBundleError(Exception):
    """Raised when a reset debug bundle cannot be exported."""


def _sanitize_filename_part(value: Any, *, default: str = "unknown") -> str:
    text = "" if value is None else str(value)
    return text if re.fullmatch(r"[A-Za-z0-9_-]{1,64}", text) else default


def _first_present(*values: Any, default: Any = None) -> Any:
    for value in values:
        if value is not None:
            return value
    return default


def _timestamp(created_at: datetime | None) -> tuple[str, str]:
    dt = created_at or datetime.now(timezone.utc)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    dt_utc = dt.astimezone(timezone.utc)
    return dt_utc.strftime("%Y%m%d_%H%M%S"), dt_utc.isoformat().replace("+00:00", "Z")


def _unique_archive_path(output_dir: Path, stem: str) -> Path:
    candidate = output_dir / f"{stem}.zip"
    if not candidate.exists():
        return candidate
    idx = 2
    while True:
        candidate = output_dir / f"{stem}_{idx}.zip"
        if not candidate.exists():
            return candidate
        idx += 1


# The export accepts host-generated telemetry, never arbitrary files or free text.
# In particular do not copy paths, exception messages, source lines, operator
# names, command kwargs or experiment labels into support archives.
_TOKEN_FIELDS = frozenset("""
schema_version kind session_id snapshot_id generation fault_generation source
capture_reason reason trigger_reason end_reason reset_cause_name reset_flag_names
reset_flag_summary fault_task_name4 classification observation role phase reason_name
phase_name names last_event_name fault_code regulator channel state status
receive_source last_frame_kind last_mcu_rx_kind command_type command_name opcode
exception_type utc host_time_utc app_version app_commit commit artifact_sha256
level event axis command connection_phase black_box_reason boot_stage_name fault_stage_name
last_fault_name last_task_name watchdog_late_task_name active_command_name
Orch_stack_phase_name Orch_phase_name
state_sha256 calibration_ref intent_ref well_ref stock_ref head_ref plan
""".split())
_LOG_WORDS = frozenset("""
reg preg repr regr pr rf xy print refuel regulator pressure syringe valve extent limit step
vacuum enter exit auto safety requested reference switch release approach fine probe
home homing reset failed failure fail fault timeout start stop done success
ok complete completed target position pos steps motor active hold recovery
watchdog error warn stale invalid sensor reason phase seq cmd count boot
""".split())


def _shareable(value, key=""):
    if isinstance(value, dict):
        return {name: _shareable(v, name) for name, v in value.items()
                if re.fullmatch(r"[A-Za-z0-9_]{1,80}", name)
                and name not in {"kwargs", "thread_dump", "traceback", "paths", "environment",
                                 "stock_id", "well_id", "intent_id", "operator", "hostname"}}
    if isinstance(value, (list, tuple)):
        return [_shareable(item, key) for item in value]
    if isinstance(value, str):
        if key == "text":
            words = re.findall(r"[A-Za-z_]+", value[:512])
            return " ".join(w for w in words if w.lower() in _LOG_WORDS) or "[redacted]"
        if key in _TOKEN_FIELDS and re.fullmatch(r"[a-zA-Z0-9_.:+-]{1,128}", value):
            return value
        if key in {"phase", "failure_reason"} and re.fullmatch(r"[a-z ]{1,96}", value):
            # Human-readable regulator enums from the status decoder.
            return value
        if key == "reset_flag_summary" and re.fullmatch(r"[a-z_]+(?:, [a-z_]+)*", value):
            return value
        return "[redacted]"
    return value if isinstance(value, (int, float, bool)) else None


def _read_snapshot(entry, session_id, modern):
    path = entry.get("path")
    if not path:
        raise ValueError("no_capture")
    with Path(path).open("rb") as handle:
        raw = handle.read(MAX_SNAPSHOT_BYTES + 1)
    if len(raw) > MAX_SNAPSHOT_BYTES:
        raise ValueError("oversize")
    body = json.loads(raw)
    if not isinstance(body, dict) or body.get("reason") != entry.get("reason"):
        raise ValueError("reason_mismatch")
    if modern:
        generation = body.get("incident", {}).get("connection", {}).get("generation")
        if (not entry.get("snapshot_id") or body.get("snapshot_id") != entry["snapshot_id"]
                or not generation or generation != entry.get("generation")
                or not session_id or body.get("session_id") != session_id):
            raise ValueError("identity_mismatch")
    return _shareable(body)


def _reset_history(path, cutoff):
    """Only the bounded tail, never later reports appended before a delayed export."""
    with Path(path).open("rb") as handle:
        offset = max(0, handle.seek(0, os.SEEK_END) - 128 * 1024)
        handle.seek(offset)
        lines = handle.read(128 * 1024).splitlines()
    if offset:
        lines = lines[1:]  # May begin in a partial line.
    omitted = bool(offset or len(lines) > 32)
    rows = []
    for line in lines[-32:]:
        try:
            row = json.loads(line)
            if not isinstance(row, dict):
                raise ValueError
            if cutoff and (not row.get("host_time_utc") or row["host_time_utc"] > cutoff):
                omitted = True
                continue
            rows.append(json.dumps(_shareable(row)) + "\n")
        except (TypeError, ValueError, RecursionError):
            omitted = True
    return "".join(rows), omitted


def _resolve_output_dir(output_dir: str | os.PathLike[str] | None) -> Path:
    if output_dir is None:
        return (Path.home() / "Downloads").resolve()
    return Path(output_dir).expanduser().resolve()


def _archive_path(top_dir: str, *parts: str) -> str:
    return Path(top_dir, *parts).as_posix()


def _snapshot_entries(context: dict[str, Any]) -> list[dict[str, Any]]:
    direct = context.get("black_box_snapshots")
    if direct is not None:
        return [dict(item or {}) for item in list(direct or [])]
    machine = dict(context.get("machine") or {})
    return [dict(item or {}) for item in list(machine.get("black_box_snapshots") or [])]


def export_reset_debug_bundle(
    context: dict[str, Any],
    output_dir: str | os.PathLike[str] | None = None,
    *,
    created_at: datetime | None = None,
) -> dict[str, Any]:
    context = dict(context or {})
    reset_report = dict(context.get("reset_report") or {})
    connection_loss_report = dict(
        context.get("connection_loss_report")
        or context.get("serial_connection_lost_report")
        or {}
    )
    bundle_kind = str(context.get("bundle_kind") or "").strip()
    if not bundle_kind:
        if reset_report:
            bundle_kind = "reset_report"
        elif connection_loss_report:
            bundle_kind = "connection_loss"
        else:
            bundle_kind = "reset_report"
    if bundle_kind == "reset_report" and not reset_report:
        raise ResetDebugBundleError("No reset report is available to export.")
    if bundle_kind == "connection_loss" and not connection_loss_report:
        raise ResetDebugBundleError("No connection-loss report is available to export.")
    if bundle_kind not in {"reset_report", "connection_loss"}:
        raise ResetDebugBundleError(f"Unsupported debug bundle kind: {bundle_kind or 'unknown'}")

    out_dir = _resolve_output_dir(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    timestamp_for_name, exported_at_utc = _timestamp(created_at)
    machine = dict(context.get("machine") or {})
    session_id = (
        context.get("black_box_session_id")
        or machine.get("black_box_session_id")
        or connection_loss_report.get("session_id")
    )
    if not re.fullmatch(r"\d{8}T\d{6}Z-[a-f0-9]{8}|session-[a-f0-9]{1,32}", str(session_id)):
        session_id = None
    reset_seq32 = _first_present(reset_report.get("seq32"), reset_report.get("reset_seq32"))
    if bundle_kind == "reset_report":
        reset_cause = reset_report.get("reset_cause_name") or reset_report.get("reset_cause") or "reset"
        seq32 = _first_present(reset_seq32, default="unknown_seq")
        archive_stem = (
            f"LabCraft_reset_debug_bundle_{timestamp_for_name}_"
            f"{_sanitize_filename_part(reset_cause, default='reset')}_"
            f"{_sanitize_filename_part(seq32, default='unknown_seq')}"
        )
    else:
        reason = connection_loss_report.get("reason") or "connection_loss"
        archive_stem = (
            f"LabCraft_connection_lost_debug_bundle_{timestamp_for_name}_"
            f"{_sanitize_filename_part(reason, default='connection_loss')}_"
            f"{_sanitize_filename_part(session_id, default='unknown_session')}"
        )
    archive_path = _unique_archive_path(out_dir, archive_stem)
    top_dir = archive_path.stem

    snapshots = _snapshot_entries(context)
    connection = machine.get("connection") or {}
    generation = connection.get("generation")
    modern = ("connection" in machine or "black_box_last_write_result" in machine
              or any(s.get("snapshot_id") or s.get("generation") for s in snapshots))
    reset = bundle_kind == "reset_report"
    observation = (machine.get("reset_observation") or {}) if reset else {}
    selected_id = observation.get("snapshot_id") if reset else connection_loss_report.get("snapshot_id")
    selected_path = connection_loss_report.get("black_box_log_path") if not reset else None
    if reset and not modern:
        legacy = [s.get("path") for s in snapshots if s.get("reason") == "reset_report"]
        selected_path = legacy[0] if len(legacy) == 1 else None

    identity = machine.get("identity") or {}
    port = context.get("port") or machine.get("port") or connection_loss_report.get("port")
    profile = context.get("profile") or machine.get("profile")
    manifest = {
        "schema_version": SCHEMA_VERSION, "bundle_kind": bundle_kind,
        "exported_at_utc": exported_at_utc, "archive_name": archive_path.name,
        "bundle_root": top_dir, "session_id": session_id,
        "reset": _shareable(dict(reset_report, seq32=reset_seq32)) if reset else None,
        "reset_observation": _shareable(observation) or None,
        "connection_loss": _shareable(connection_loss_report) if not reset else None,
        "connection": _shareable(connection) or None,
        "machine": {
            "port": port if re.fullmatch(r"COM\d+|/dev/tty(?:USB|ACM|AMA|S)\d+", str(port)) else None,
            "profile": profile if re.fullmatch(r"labcraft_v\d+", str(profile)) else None,
        },
        "app": _shareable({k: identity.get(k) for k in ("app_version", "app_commit")}),
        "firmware": _shareable(identity.get("firmware")),
        "platform": {"system": platform.system(), "python_version": platform.python_version()},
        "privacy": "Free text, paths, hostname and customer labels omitted. MCU text reduced to technical keywords.",
        "capture": {
            "connection_unknown": not generation,
            "snapshot_list_possibly_truncated": len(snapshots) >= 64,
            "firmware_identity_unknown": not identity.get("firmware"),
            "primary_missing": True,
            "older_snapshots_excluded": max(0, len(snapshots) - 8),
        },
        "included_files": [], "missing_files": [], "black_box_snapshots": [],
    }
    missing = manifest["missing_files"]
    if not snapshots:
        missing.append({"kind": "black_box_snapshot", "reason": "none_available"})

    with zipfile.ZipFile(archive_path, "x", compression=zipfile.ZIP_DEFLATED) as zf:
        def include(kind, relative, data):
            arcname = _archive_path(top_dir, relative)
            manifest["included_files"].append({"kind": kind, "archive_path": arcname})
            zf.writestr(arcname, data if isinstance(data, str) else json.dumps(data, indent=2) + "\n")
            return arcname

        if reset:
            include("current_reset_report", "reset_report/current_reset_report.json", manifest["reset"])
            path = context.get("reset_report_log_path")
            state = (context.get("reset_write") or {}).get("state")
            manifest["capture"]["reset_history_write"] = state
            try:
                if not path:
                    raise FileNotFoundError
                history, omitted = _reset_history(path, observation.get("utc"))
                manifest["capture"]["reset_history_incomplete"] = omitted or state in ("pending", "failed")
                include("board_reset_reports_jsonl", "reset_report/board_reset_reports.jsonl", history)
            except OSError as exc:
                missing.append({"kind": "board_reset_reports_jsonl", "error": type(exc).__name__})
        else:
            include("current_connection_loss_report", "connection_loss/current_connection_loss_report.json",
                    manifest["connection_loss"])

        for idx, entry in enumerate(snapshots[-8:], 1):
            reason = _sanitize_filename_part(entry.get("reason"))
            same = bool(generation and generation == entry.get("generation"))
            role = ("same_generation_context" if same else "historical_context") if modern else "same_session_context"
            item = _shareable({k: entry.get(k) for k in ("snapshot_id", "generation", "host_time_utc")})
            item.update(reason=reason, role=role, included=False)
            manifest["black_box_snapshots"].append(item)
            try:
                body = _read_snapshot(entry, session_id, modern)
            except (OSError, ValueError, TypeError, AttributeError, RecursionError) as exc:
                state = entry.get("write_ticket", entry).get("state")
                error = (state if isinstance(exc, FileNotFoundError) and state in ("failed", "pending")
                         else type(exc).__name__)
                missing.append({"kind": "black_box_snapshot", "reason": reason, "error": error})
                continue

            matches = (entry.get("snapshot_id") == selected_id if selected_id else
                       not modern and selected_path and str(entry.get("path")) == str(selected_path))
            if (matches and (not modern or same) and (reason == "reset_report") == reset
                    and manifest["capture"]["primary_missing"]):
                item["role"] = "primary_trigger"
                manifest["capture"]["primary_missing"] = False
            relative = f"black_box/{reason}/{reason}.json"
            if _archive_path(top_dir, relative) in zf.namelist():
                relative = f"black_box/{reason}/{idx}_{reason}.json"
            item.update(archive_path=include("black_box_snapshot", relative, body), included=True)

        include("manifest", "manifest.json", manifest)

    return {
        "archive_path": str(archive_path), "archive_name": archive_path.name,
        "archive_size_bytes": int(archive_path.stat().st_size), "manifest": manifest,
    }
