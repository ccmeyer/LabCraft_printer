import json
import re
import time
import threading
import uuid
from collections import deque
from datetime import datetime, timezone
from pathlib import Path


SCHEMA_VERSION = "host_black_box_v3"
MAX_SNAPSHOT_BYTES = 2 * 1024 * 1024
MAX_LOG_BYTES = 64 * 1024 * 1024
MAX_RESET_LOG_BYTES = 2 * 1024 * 1024


class EvidenceWriter:
    """A bounded, non-waiting handoff. The writer never calls back into Qt."""

    def __init__(self, *, max_pending=4):
        self._max_pending = max_pending
        self._jobs = deque()
        self._lock = threading.Lock()
        self._idle = threading.Event()
        self._idle.set()

    def submit(self, job, ticket):
        with self._lock:
            if len(self._jobs) >= self._max_pending:
                raise RuntimeError("Evidence writer backlog full")
            self._jobs.append((job, ticket))
            if self._idle.is_set():
                self._idle.clear()
                try:
                    threading.Thread(target=self._drain, name="LabCraftEvidence", daemon=True).start()
                except Exception:
                    self._jobs.pop()
                    self._idle.set()
                    raise

    def _drain(self):
        while True:
            with self._lock:
                if not self._jobs:
                    self._idle.set()
                    return
                job, ticket = self._jobs.popleft()
            try:
                job()
                ticket.update(state="written")
            except Exception as exc:
                ticket.update(state="failed", error=type(exc).__name__)

    def wait(self, timeout=5):
        """For teardown and offline verification. Fault handlers never wait for disk."""
        return self._idle.wait(timeout)


def append_reset_entry(path, entry):
    data = (json.dumps(entry, sort_keys=True) + "\n").encode("utf-8")
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("ab") as handle:
        if handle.tell() + len(data) > MAX_RESET_LOG_BYTES:
            raise OSError("Reset history full. Archive the existing log before further recording.")
        handle.write(data)


def utc_now_iso():
    return datetime.now(timezone.utc).isoformat()


def _filename_timestamp():
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def _safe_filename_part(value):
    text = str(value or "unknown").strip().lower()
    text = re.sub(r"[^a-z0-9_.-]+", "_", text)
    text = text.strip("._-")
    return text or "unknown"


def _json_safe(value):
    try:
        json.dumps(value)
        return value
    except TypeError:
        if isinstance(value, dict):
            return {str(k): _json_safe(v) for k, v in value.items()}
        if isinstance(value, (list, tuple, deque)):
            return [_json_safe(v) for v in value]
        return str(value)


class HostBlackBoxRecorder:
    def __init__(self, log_dir=None, *, event_limit=512, snapshot_limit=64):
        self.session_id = f"{_filename_timestamp()}-{uuid.uuid4().hex[:8]}"
        if log_dir is None:
            log_dir = Path(__file__).resolve().parents[1] / "logs" / "machine_black_box"
        self.log_dir = Path(log_dir)
        self.events = deque(maxlen=int(event_limit))
        self.snapshots = deque(maxlen=int(snapshot_limit))
        self.writer = EvidenceWriter()
        self.generation = None

    def record(self, kind, payload=None, *, monotonic_ns=None):
        entry = {
            "host_time_utc": utc_now_iso(),
            "monotonic_ns": int(monotonic_ns if monotonic_ns is not None else time.monotonic_ns()),
            "generation": self.generation,
            "kind": str(kind or "event"),
            "payload": _json_safe(dict(payload or {})),
        }
        self.events.append(entry)
        return dict(entry)

    def recent_events(self):
        return [dict(event) for event in self.events]

    def recent_snapshots(self):
        # The incident freezes the list immediately. Only the writer status
        # needs to remain observable if the user exports after the disk write.
        return [dict(snapshot, write_ticket=snapshot) for snapshot in self.snapshots]

    def write_snapshot(self, snapshot):
        snapshot = dict(snapshot or {})
        reason = str(snapshot.get("reason") or "snapshot")
        snapshot.setdefault("schema_version", SCHEMA_VERSION)
        snapshot.setdefault("host_time_utc", utc_now_iso())
        snapshot.setdefault("session_id", self.session_id)
        identifier = uuid.uuid4().hex
        snapshot["snapshot_id"] = identifier
        filename = (f"{_filename_timestamp()}_{time.monotonic_ns()}_{identifier}_"
                    f"{_safe_filename_part(reason)[:48]}.json")
        path = self.log_dir / filename
        ticket = {
            "path": str(path), "snapshot_id": identifier, "reason": reason,
            "session_id": self.session_id, "generation": self.generation,
            "host_time_utc": snapshot["host_time_utc"], "state": "pending",
        }
        self.writer.submit(lambda: self._persist(path, snapshot), ticket)
        self.snapshots.append(ticket)
        return {"path": str(path), "error": None, "snapshot_id": identifier, "queued": True}

    def _persist(self, path, snapshot):
        self.log_dir.mkdir(parents=True, exist_ok=True)
        data = json.dumps(_json_safe(snapshot), separators=(",", ":")).encode("utf-8")
        if len(data) > MAX_SNAPSHOT_BYTES:
            # Keep the trigger, command frontier and latest diagnostics first.
            snapshot["storage_truncated"] = True
            for key in ("status_history", "command_events", "black_box_events"):
                snapshot[key] = snapshot.get(key, [])[-16:]
            data = json.dumps(_json_safe(snapshot), separators=(",", ":")).encode("utf-8")
        if len(data) > MAX_SNAPSHOT_BYTES:
            raise OverflowError("Snapshot too large")
        total = len(data)
        for count, existing in enumerate(self.log_dir.glob("*.json"), 1):
            total += existing.stat().st_size
            if count >= 256 or total > MAX_LOG_BYTES:
                raise OverflowError("Evidence storage full")
        # No rotation of customer evidence. Stop at the cap and report the gap.
        tmp_path = path.with_suffix(".tmp")
        stream = tmp_path.open("xb")
        try:
            with stream as fh:
                fh.write(data)
            tmp_path.replace(path)
        finally:
            tmp_path.unlink(missing_ok=True)
