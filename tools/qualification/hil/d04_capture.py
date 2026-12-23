"""Host-side D04 collection hooks. No connection, actuator, recovery or admission API."""

from collections import deque
from contextlib import contextmanager
from time import monotonic_ns

from . import d04, d04_replay
from .batch import require


class Collector:
    """Observe a single prepared route. The peer owns transport and all app decisions.

    Check the next frame before the peer writes it. Any failure permanently
    closes this instance to further writes, including automatic retries.
    Independent replay still checks raw input, receipts and reopened files.
    """

    def __init__(self, trace, controller, profile, bounds, reader, hello, *, geometry):
        self.trace = trace
        self.controller = controller
        self.profile = profile
        self.bounds = bounds
        self.reader = reader
        self.generation = reader.generation
        self.session = controller.machine._regulator_session
        self.hello = hello
        self.geometry = geometry
        self.route = self.guard = None
        self.acks = deque()
        self.idle = {}
        self.paused = False
        self.failure = None
        self.returned = False

    def stop(self, reason):
        """Close the observation to further work. This cannot stop a machine."""
        if self.failure is None:
            self.failure = str(reason) or "D04 interrupted"
            self.trace.record("error", self.failure)

    @contextmanager
    def _observe(self):
        require(self.failure is None, "D04 collection stopped")
        try:
            require(self.controller.machine.reader is self.reader
                    and self.reader.generation == self.generation
                    and self.controller.machine._regulator_session == self.session,
                    "Reader or MCU session replaced")
            yield
        except Exception as exc:
            self.stop(exc)
            raise

    def delivery(self, frame):
        """Run on delivery, before handing the observed message to the app."""
        import Machine_FreeRTOS as mcu

        with self._observe():
            self.trace.delivery(frame)
            require(frame["__host_rx_generation"] == self.generation, "Stale callback")
            if "ack_cmd" in frame:
                require(frame["ack_cmd"] == mcu.CMD_QUEUE_ACK and self.acks
                        and frame["ack_result"] == "accepted" and frame["seq32"] == self.acks[0]
                        and frame["seq8"] == self.acks[0] % 256, "Unexpected D04 acknowledgment")
                self.acks.popleft()
                self.idle.clear()
                return
            motion = frame.get("Regulator_motion") or {}
            require(motion.get("session") == self.session and motion.get("fault_id") == 0
                    and frame.get("Pause_watermark_reached") == 0
                    and frame.get("Transport_paused") in (0, 1), "Unexpected D04 status")
            self.paused = bool(frame["Transport_paused"])
            depth = "cmd_depth" in frame
            if depth:
                d04.water_status(frame)
            if self.guard is not None:
                self.guard.observe(frame, frame["__host_rx_monotonic_ns"])
            elif not depth:
                require(frame.get("print_active") == frame.get("refuel_active") == 1,
                        "Regulation inactive")
            counters = tuple(frame[k] for k in ("Current_command", "Last_completed",
                                                 "Last_accepted", "Last_retired"))
            if (self.paused or self.acks or frame.get("cmd_depth", 0) or len(set(counters)) != 1
                    or "Dispense_result" in frame):
                self.idle.clear()
            else:
                self.idle[depth] = (counters[0], frame["__host_rx_monotonic_ns"],
                                    None if depth else tuple(frame[k] for k in "XYZ"))

    def handoff(self, name):
        with self._observe():
            require(not self.returned, "D04 already returned")
            if self.route is None:
                require(name == "ready", "Missing ready handoff")
                self.route = d04.plan(self.controller, self.profile, self.bounds, self.generation, self.hello)
                self.guard = d04.Guard(self.route, self.route.frontier)
            if self.geometry is not None:
                self.geometry.compare(self.controller, self.route)
            receipt = d04.observe_boundary(self.route, self.controller, self.profile, self.bounds, name)
            _, position, saved = receipt
            frontier = self.route.frontier + self.guard.index
            now = monotonic_ns()
            require(len(self.idle) == 2 and self.idle[False][2] == position
                    and all(seq == frontier and 0 <= now - at < 2_500_000_000 for seq, at, _ in self.idle.values()),
                    "Missing fresh idle depth and XYZ")
            rx = self.reader.receive_snapshot()
            require(not (rx["buffered_bytes"] or rx["read_backlog"])
                    and rx["processed_count"] == rx["frame_count"], "Reader not drained")
            if name in ("ready", "loaded"):
                require(saved == self.route.recipe.initial, "Experiment changed before print")
            elif name == "parked":
                saves = [e.value for e in self.trace.events if e.kind == "saved"]
                require(len(saves) == 4, "Missing credits before return")
                d04_replay.check_completion(saves[-1], saved)
                self.parked = saved
            elif name == "returned":
                require(saved == self.parked, "Progress changed during return")
            self.guard.boundary(name, position)
            self.trace.record("handoff", receipt)
            self.returned = name == "returned"
            self.idle.clear()

    def before_write(self, frame):
        import Machine_FreeRTOS as mcu

        with self._observe():
            require(self.guard is not None and not self.returned, "Write outside D04")
            if self.guard.index in self.route.boundaries:
                require(not self.controller.rack_recovery_required(), "Unresolved rack transfer")
                if self.geometry is not None:
                    self.geometry.compare(self.controller, self.route)
            next_well = self.guard.index == self.guard.pause_at and self.guard.control == 2
            self.guard.check(frame)
            if next_well:
                require(sum(e.kind == "saved" for e in self.trace.events) == 2,
                        "C1 before durable B1 credit")
            code = frame[2]
            dispense = code == mcu.CMD_MAP["DISPENSE"]
            pause = code == mcu.CMD_MAP["PAUSE"]
            resume = code == mcu.CMD_MAP["RESUME"]
            require(resume == self.paused, "Missing Pause or release status")
            rx = self.reader.receive_snapshot()
            require(rx["processed_count"] == rx["frame_count"] and not rx["decoding"]
                    and not rx["delivery_failed"] and not rx["stopped"] and rx["last_rejection_ns"] is None
                    and 0 <= monotonic_ns() - rx["monotonic_ns"] < 2_500_000_000, "Reader unavailable")
            if dispense or pause or resume:
                require(not (rx["buffered_bytes"] or rx["read_backlog"]), "Pending reader bytes")
            if pause or resume:
                require(not self.acks, "Control with outstanding ACK")
            else:
                self.acks.append(self.route.frontier + self.guard.index)
            self.idle.clear()
            snapshot = self.trace.write(frame, self.reader, self.controller.model.experiment_model)
            if dispense or resume:
                saves = [e.value for e in self.trace.events if e.kind == "saved"]
                if resume:
                    self.guard.resume(monotonic_ns(), snapshot, len(saves))
                    if len(saves) == 2:
                        require(saves[-1] == snapshot, "Changed B1 checkpoint before Resume")
                else:
                    self._intent(snapshot, saves)
                    if self.guard.index == self.guard.pause_at:
                        self.guard.pending_b1 = snapshot

    def _intent(self, snapshot, saves):
        plan, doc, progress = snapshot.decode()
        previous = saves[-1] if saves else self.route.recipe.initial
        original, checkpoint, before = previous.decode()
        require(plan == original and doc.session_id == checkpoint.session_id and progress == before
                and doc.last_dispense == checkpoint.last_dispense and not doc.reviews
                and len(doc.intents) == 1 and len(saves) < 4, "Changed progress before write")
        intent, = doc.intents
        binding = intent.dispense
        require(intent.command_seq32 == self.acks[-1] and intent.well_id == d04.WELLS[len(saves)]
                and intent.stock_id == self.route.recipe.stock and intent.commanded_droplets == 10
                and intent.baseline_added == 0 and intent.status == "pending"
                and binding and not binding.result and binding.session == self.session
                and binding.printer_head_id == self.route.plate.head
                and binding.calibration_record_key == self.route.plate.calibration,
                "Missing D04 intent before write")
