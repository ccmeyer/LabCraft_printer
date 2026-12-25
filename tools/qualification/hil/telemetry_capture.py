"""Passive, bounded app telemetry. Its data never authorizes an operation."""

from collections import deque
from copy import deepcopy
import json
from pathlib import Path
from threading import Condition
import time


MAX_PENDING = 8192
MAX_ROW_BYTES = 64 * 1024
_BATCH_ROWS = 64
_CLOSE_TIMEOUT = 1.0
_RESERVED_FIELDS = {"kind", "seq", "t_ns"}


def attach_telemetry(machine, path, session):
    """Attach to the existing app callbacks using a new file outside Git worktrees."""
    if getattr(machine, "_telemetry_capture", None) is not None:
        raise ValueError("Telemetry already attached")
    if not isinstance(session, str) or not session.strip() or len(session) > 128:
        raise ValueError("Expected a bounded telemetry session identity")
    path = Path(path)
    if (not path.is_absolute() or path.resolve() != path
            or any((parent / ".git").exists() for parent in path.parents)):
        raise ValueError("Expected an absolute external telemetry path")
    recorder = _Telemetry(machine, path, session)
    machine._telemetry_capture = recorder
    return recorder


class _Telemetry:
    def __init__(self, machine, path, session):
        from HostBlackBoxLog import EvidenceWriter, MAX_LOG_BYTES

        self._machine = machine
        self._wake = Condition()
        self._queue = deque()
        self._next = 0
        self._closing = False
        self._budget = MAX_LOG_BYTES
        self._written_bytes = 0
        self.dropped = 0
        self.error = None
        self._queue.append(self._row("start", {"version": 1, "session": session}))
        self._writer = EvidenceWriter(max_pending=1)
        self._output = path.open("xb", buffering=0)
        try:
            # Keep one background job alive for the session, including idle gaps.
            self._writer.submit(self._run, {})
        except Exception:
            self._output.close()
            raise

    def _row(self, kind, fields):
        row = {"kind": kind, "seq": self._next, "t_ns": time.monotonic_ns(), **fields}
        self._next += 1
        return row

    def record(self, kind, fields):
        """Snapshot a small evidence row and enqueue it without file I/O or disk waits."""
        if self._closing or self.error is not None:
            return False
        payload = None
        if (isinstance(kind, str) and 0 < len(kind) <= 64 and kind not in ("start", "end")
                and isinstance(fields, dict) and not _RESERVED_FIELDS.intersection(fields)):
            try:
                payload = deepcopy(fields)
            except Exception:
                pass
        with self._wake:
            if self._closing or self.error is not None:
                return False
            if len(self._queue) >= MAX_PENDING or payload is None:
                self.dropped += 1
                return False
            self._queue.append(self._row(kind, payload))
            self._wake.notify()
            return True

    def _write(self, rows):
        parts = []
        batch_bytes = 0
        for row in rows:
            data = (json.dumps(row, separators=(",", ":"), allow_nan=False) + "\n").encode()
            batch_bytes += len(data)
            if len(data) > MAX_ROW_BYTES or self._written_bytes + batch_bytes > self._budget:
                raise OSError("Telemetry file or row limit reached")
            parts.append(data)
        if self._output.write(b"".join(parts)) != batch_bytes:
            raise OSError("Short telemetry write")
        self._written_bytes += batch_bytes

    def _run(self):
        try:
            with self._output:
                while True:
                    with self._wake:
                        self._wake.wait_for(lambda: self._queue or self._closing)
                        if self.error is not None:
                            return
                        if self._queue:
                            batch = [self._queue.popleft() for _ in range(min(_BATCH_ROWS, len(self._queue)))]
                            finished = False
                        else:
                            batch = [self._row("end", {"dropped": self.dropped})]
                            finished = True
                    self._write(batch)
                    if finished:
                        return
        except Exception as exc:
            with self._wake:
                self.error = self.error or f"{type(exc).__name__}: {exc}"
                self._queue.clear()

    def close(self):
        """Detach immediately, then allow a bounded drain on the background writer."""
        if getattr(self._machine, "_telemetry_capture", None) is self:
            self._machine._telemetry_capture = None
        with self._wake:
            self._closing = True
            self._wake.notify()
        if not self._writer.wait(timeout=_CLOSE_TIMEOUT):
            with self._wake:
                self.error = self.error or "Telemetry writer still busy at shutdown"
                self._queue.clear()
        return self.error is None
