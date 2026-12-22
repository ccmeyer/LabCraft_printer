"""Offline array observations. No port, command sender, machine factory or grant."""

from dataclasses import dataclass
from pathlib import Path
from time import monotonic_ns
from threading import Lock

from .tracked import Snapshot


@dataclass(frozen=True)
class Event:
    at: int
    kind: str
    value: object = None


@dataclass(frozen=True)
class Recipe:
    """Frozen independent inputs for one four-well replay, in planned order."""

    initial: Snapshot
    targets: tuple[tuple[str, tuple[int, int, int]], ...]
    stock: str
    session: int
    generation: str
    hello: int


def snapshot(experiment):
    return Snapshot(*(Path(p).read_bytes() for p in (
        experiment.execution_plan_file_path, experiment.execution_resume_file_path,
        experiment.progress_file_path)))


class Observer:
    """Record actual byte boundaries, delivery order and disk state on the simulated link."""

    def __init__(self):
        self.events = []
        self._lock = Lock()

    def record(self, kind, value=None):
        # The UART reader and application thread share the same event clock.
        with self._lock:
            self.events.append(Event(monotonic_ns(), kind, value))

    def delivery(self, frame):
        self.record("delivery", (frame["__host_rx_generation"], frame["__host_rx_sequence"],
                                 frame["__host_rx_monotonic_ns"]))

    def write(self, frame, reader, experiment):
        rx = reader.receive_snapshot()
        saved = snapshot(experiment)
        self.record("write", (bytes(frame), saved, rx["generation"], rx["frame_count"],
                              rx["processed_count"], rx["buffered_bytes"], rx["read_backlog"]))
        return saved


class HistoryProbe:
    """Run isolated history jobs. Results never reach printer settings or calibration."""

    def __init__(self, owner, store, stream, observer):
        self.owner, self.store, self.stream = owner, store, stream
        self.observer = observer
        self.pending = None

    def start(self, name):
        from CalibrationHistoryLookup import HistoryJob

        if self.pending is not None:
            raise ValueError("Overlapping history requests")
        self.observer.record("lookup", name)
        finished = []
        self.pending = HistoryJob(self.owner, self.store, lambda job: self._ready(name, job, finished),
                                  stream=self.stream, rebuild=name == "refresh")
        # Distinguish worker completion from delayed Qt publication.
        self.pending.future.add_done_callback(lambda _: finished.append(monotonic_ns()))

    def cancel(self):
        if self.pending is None:
            raise ValueError("No outstanding history job")
        job, self.pending = self.pending, None
        job.cancel()
        self.observer.record("cancel")

    def _ready(self, name, job, finished):
        if job is not self.pending:
            self.observer.record("stale", name)
            return
        self.pending = None
        try:
            _, staged, metrics = job.result()
            if not job.current(self.store):
                self.observer.record("stale", name)
                if staged is not None:
                    staged.close()
                return
            if staged is not None:
                self.store.publish_advisory_index(staged)
            self.observer.record("result", (name, dict(metrics, worker_done_ns=finished[0]), staged is not None))
        except Exception as exc:
            self.observer.record("error", str(exc))


def run_offline(peer, history, wait_for_lookup):
    """Drive the simulated peer. Expectations and measurements live in array_replay."""
    history.start("idle")
    peer.idle()
    wait_for_lookup()
    history.start("busy")
    peer.begin()
    for index in range(4):
        seq = peer.acknowledge()
        if index == 1:
            # The device can ACK the second well while the Pi history lookup
            # is busy. Waiting before the ACK can spuriously trigger a retry.
            wait_for_lookup()
            peer.pause_and_resume(seq)
        peer.finish(index, seq)
    reopened = peer.reopen()
    finish_history(history, wait_for_lookup)
    return reopened


def finish_history(history, wait_for_lookup):
    history.start("repeat")
    wait_for_lookup()
    history.start("cancel")
    history.cancel()
    history.start("refresh")
    wait_for_lookup()
