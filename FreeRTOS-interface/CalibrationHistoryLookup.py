"""Calibration history jobs. Only the owner thread touches Qt or publishes derived files."""
from collections import defaultdict
from concurrent.futures import CancelledError, ThreadPoolExecutor
from copy import deepcopy
import os
from tempfile import TemporaryDirectory
from threading import Event
from time import perf_counter

from PySide6.QtCore import QTimer

from CalibrationMemoryAggregator import CalibrationMemoryAggregator
from CalibrationRecordingReader import CalibrationRecordingReader


# A quick cancel/restart cannot launch concurrent scans of the same history.
_POOL = ThreadPoolExecutor(max_workers=1, thread_name_prefix="calibration-history")


class HistoryChanged(RuntimeError):
    pass


class _PendingIndex:
    """Stage only derived JSON, on the same filesystem as its final destination."""

    def __init__(self, aggregator, snapshots):
        self.root = aggregator.root_dir
        self.temp = TemporaryDirectory(prefix=".history-", dir=aggregator.indices_dir)
        try:
            staged = CalibrationMemoryAggregator(self.temp.name)
            self.paths = staged.publish_snapshots(snapshots)
        except BaseException:
            self.close()
            raise

    def publish_to(self, aggregator):
        if self.root != aggregator.root_dir:
            raise HistoryChanged("Calibration memory location changed.")
        for name in ("pair_memory_path", "pair_type_memory_path", "reagent_memory_path",
                     "head_type_memory_path", "recommendation_index_path"):
            os.replace(self.paths[name], getattr(aggregator, name))

    def close(self):
        self.temp.cleanup()


def _stamp(path):
    try:
        info = os.stat(path)
    except FileNotFoundError:
        return None
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


class _BatchReader(CalibrationRecordingReader):
    """One experiment, one lookup. Never share a validated bundle between requests."""

    def __init__(self, *args, scan, **kwargs):
        super().__init__(*args, **kwargs)
        self.scan = scan
        self._documents = {}

    def _once(self, path, loader):
        if path not in self._documents:
            self.scan.observe(path)
            try:
                self._documents[path] = loader()
            except (OSError, ValueError, RuntimeError) as exc:
                # Cache even an invalid index for this scan. Preserve the reader's
                # typed fallback decision for each summary and expected identity.
                self._documents[path] = exc
        result = self._documents[path]
        if isinstance(result, Exception):
            raise type(result)(*result.args)
        return result

    def _session_events(self, session_id):
        def grouped():
            self.scan.index_reads += 1
            sessions = defaultdict(list)
            for event in self._index_events():
                self.scan.check_cancelled()
                sessions[str(event.get("calibration_session_id") or "")].append(event)
            return sessions
        return self._once(self.index_path, grouped).get(session_id, ())

    def _migration_manifest(self):
        return self._once(self.migration_manifest_path, super()._migration_manifest)

    def _legacy_document(self):
        return self._once(self.legacy_path, super()._legacy_document)

    def _validate_session_run(self, directory):
        for name in ("result.json", "updates.jsonl", "run_meta.json"):
            self.scan.observe(directory / name)
        start = perf_counter()
        self.scan.validations += 1
        try:
            return super()._validate_session_run(directory)
        finally:
            self.scan.validation_seconds += perf_counter() - start


class HistoryScan:
    def __init__(self, cancelled):
        self.cancelled = cancelled
        self.inputs = {}
        self.summary_reads = self.index_reads = self.validations = 0
        self.validation_seconds = 0.0

    def reader(self, *args, **kwargs):
        return _BatchReader(*args, scan=self, **kwargs)

    def check_cancelled(self):
        if self.cancelled.is_set():
            raise CancelledError()

    def observe(self, path):
        self.check_cancelled()
        if path not in self.inputs:
            self.inputs[path] = _stamp(path)

    def run(self, root, fallback, stream, rebuild):
        start = perf_counter()
        aggregator = CalibrationMemoryAggregator(root, scan=self)
        aggregator.allow_legacy_fallback = fallback
        self.observe(aggregator.runs_dir)
        records = aggregator._build_run_records()
        self.check_cancelled()
        candidate = None
        if stream is not None:
            candidate = aggregator.get_best_online_stream_prior(**stream, run_records=records)
        self.check_cancelled()
        snapshots = aggregator.build_snapshots(records) if rebuild else None
        self.check_cancelled()
        staged = _PendingIndex(aggregator, snapshots) if rebuild else None
        try:
            self.verify()
        except BaseException:
            if staged is not None:
                staged.close()
            raise
        return candidate, staged, {
            "summary_reads": self.summary_reads, "index_reads": self.index_reads,
            "validations": self.validations, "validation_ms": self.validation_seconds * 1000,
            "unusable": sum(not item["usable"] for item in aggregator.get_source_diagnostics()),
            "lookup_ms": (perf_counter() - start) * 1000,
        }

    def verify(self):
        for path, before in self.inputs.items():
            self.check_cancelled()
            if _stamp(path) != before:
                raise HistoryChanged("Calibration history changed during lookup. Please retry.")


def _discard(future):
    if not future.cancelled() and future.exception() is None:
        _, staged, _ = future.result()
        if staged is not None:
            staged.close()


class HistoryJob:
    """Poll completed work from an owner-bound timer. Stop never waits on storage."""

    def __init__(self, owner, store, callback, *, stream=None, rebuild=False):
        self.cancelled = Event()
        self.version = self._version(store)
        self.timer = QTimer(owner)
        self.timer.setInterval(10)
        self.timer.timeout.connect(self._poll)
        self.callback = callback
        self.scan = HistoryScan(self.cancelled)
        self.recheck = None
        self.future = _POOL.submit(self.scan.run, store.root_dir,
                                   store.aggregator.allow_legacy_fallback, deepcopy(stream), rebuild)
        self.timer.start()

    @staticmethod
    def _version(store):
        return (id(store), store.root_dir, store.history_revision, store.aggregator.allow_legacy_fallback,
                _stamp(store.derived_dirty_path), _stamp(store.runtime_config_path))

    def current(self, store):
        if store is None or self.cancelled.is_set() or self.version != self._version(store):
            return False
        # The event loop may have been busy after the worker finished. Check
        # file identities at consumption, without re-reading or parsing history.
        self.scan.verify()
        return True

    def cancel(self):
        if self.cancelled.is_set():
            return
        self.cancelled.set()
        self.future.cancel()
        self.future.add_done_callback(_discard)
        self.callback = None
        self.timer.stop()
        self.timer.deleteLater()

    def _poll(self):
        if self.callback is None or not self.future.done():
            return
        # An edit may have arrived while the UI was busy with another event.
        # Recheck the observed paths off-thread before handing back the result.
        if self.future.exception() is None:
            if self.recheck is None:
                self.recheck = _POOL.submit(self.scan.verify)
                return
            if not self.recheck.done():
                return
        self.timer.stop()
        self.timer.deleteLater()
        callback, self.callback = self.callback, None
        try:
            callback(self)
        finally:
            _discard(self.future)

    def result(self):
        if self.recheck is not None:
            self.recheck.result()
        return self.future.result()
