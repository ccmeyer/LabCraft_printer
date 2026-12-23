"""Water application sequence driven only by the guarded reader and durable app state.

No port selection, synthetic acknowledgments, operator answers or recovery commands.
The supervisor owns the single-use claim, the session clock and the rack hold.
"""

from time import monotonic, monotonic_ns, sleep

from PySide6.QtCore import QCoreApplication, QTimer

from . import array_observer, d04_session
from .batch import require
from .d04_link import ApplicationLink


class WaterRun:
    """One connection. Never infer command completion from a quiet queue alone."""

    def __init__(self, app, trace, history):
        self.app = app
        self.controller, self.board = app.controller, app.board
        self.link = ApplicationLink(self.controller, app.profile, app.geometry, trace, history, app.check)
        self.capture = self.link.capture
        self.capture.service_delivery = self._deliver
        self.collector = self.capture.collector
        self.history, self.trace = history, trace
        self.prompt = None
        self.startup_frontier = sum(len(s.commands) for s in d04_session.START)
        self.board.status_dispatch = True
        self.board.require_gripper_confirmation.connect(self._prompt)
        self.controller.error_occurred_signal.connect(self._refused)

    def _refused(self, *reason):
        self.collector.stop("Controller refused Water operation: " + " ".join(map(str, reason)))

    def _prompt(self, action):
        if self.prompt or self.capture.confirmed or action != "OPEN":
            self.collector.stop("Unexpected gripper prompt")
        self.prompt = action

    def _deliver(self):
        """Finish an arriving report before a boundary, without pumping the send queue."""
        sleep(.003)
        QCoreApplication.processEvents()
        self.capture.check()
        require(self.link.is_open, "Water reader unavailable")
        if self.capture.window is None:
            c = self.collector
            require(c.returned and len(c.idle) == 2 and not c.paused and not c.acks
                    and c.idle[False][2] == c.route.withdrawn
                    and all(seq == c.route.frontier + len(c.route.commands)
                            and 0 <= monotonic_ns() - at < 2_500_000_000 for seq, at, _ in c.idle.values()),
                    "Changed D04 withdrawal while delivering status")

    def _service(self):
        """Process Qt deliveries, including while the parent awaits an observation."""
        QCoreApplication.processEvents()
        c = self.collector
        require(not c.failure, c.failure)
        if self.capture.closed:
            return
        self.capture.check()
        state = self.link.reader.receive_snapshot()
        require(self.link.is_open and not state["stopped"] and not state["delivery_failed"]
                and state["last_rejection_ns"] is None, "Water reader unavailable")
        if state["frame_count"]:
            require(0 <= monotonic_ns() - state["monotonic_ns"] < 2_500_000_000, "Water status silence")
        self.board.pump_send_queue()
        require(not c.failure, c.failure)

    def _wait(self, reason, ready, timeout=30):
        end = monotonic() + timeout
        while True:
            self._service()
            require(monotonic() < end, "Timed out waiting for " + reason)
            if ready():
                return
            sleep(.003)

    def _drained(self):
        return (not self.capture.replies and not self.board._pending_acks and not self.collector.acks
                and self.board._reader_dispatch_ready(require_empty_buffer=True)
                and not self.link.in_waiting)

    def _idle(self, index):
        c = self.collector
        seq = c.route.frontier + index if c.route else self.startup_frontier
        return (self._drained() and len(c.idle) == 2 and not c.paused
                and all(n == seq and 0 <= monotonic_ns() - at < 2_500_000_000
                        for n, at, xyz in c.idle.values()))

    def _stage(self, step):
        if step.name != "initial":
            d04_session.issue(self.controller, step.name)
        self._wait(step.name, lambda: self.capture.window.ready(monotonic_ns()) and self._drained()
                   and self.board.check_if_all_completed(), step.timeout)
        self.capture.settled(step.name)

    def _handoff(self, name):
        c = self.collector
        index = next(i for i, (label, _) in c.route.boundaries.items() if label == name)
        self._wait(name, lambda: c.guard.index == index and self._idle(index)
                   and self.board.check_if_all_completed() and not self.controller._rack_in_use()
                   and self.controller.get_array_run_state() == "idle", 120)
        self.capture.handoff(name)

    def _pickup(self):
        c = self.collector
        self._wait("ready", lambda: self._idle(0) and self.board._reader_dispatch_ready())
        self.capture.handoff("ready")
        self._wait("pickup", lambda: self._idle(0) and self.board._reader_dispatch_ready())
        require(c.idle[False][2] == c.route.home, "Changed pickup origin")
        require(self.controller.pick_up_printer_head(0), "Pickup refused")
        self._wait("Open retirement", lambda: self.prompt and self._idle(1))
        transfer = self.board._rack_transfer
        require(transfer and transfer.prompt and c.idle[False][2] == c.route.home, "Missing first Open")
        command = transfer.prompt

        def verify_open():
            self._wait("Open review", lambda: self._idle(1))
            require(transfer is self.board._rack_transfer and command is transfer.prompt
                    and c.idle[False][2] == c.route.home, "Open changed during confirmation")

        self.capture.confirm_open(self.prompt, verify_open=verify_open)
        transfer.confirm(command, True)
        self._handoff("loaded")

    def _print(self):
        c = self.collector
        guard = c.guard
        self._wait("loaded review", lambda: self._idle(guard.index) and self.board._reader_dispatch_ready())
        require(c.idle[False][2] == c.route.plate.origin, "Changed plate approach")
        self.controller.print_array(evap_plate_dock_confirmed=True)
        self._wait("B1 in progress", lambda: guard.index == guard.pause_at and self._drained()
                   and guard.in_flight(monotonic_ns()), 120)
        require(self.controller.pause_commands(), "Pause refused")

        def paused():
            if not c.paused or not self._drained():
                return False
            # If B1 won the race it must already have exactly one durable credit.
            # Otherwise two fresh paused halves must still identify the same pending B1.
            saves = sum(e.kind == "saved" for e in self.trace.events)
            if saves == 2 and guard.awaiting_position:
                return False
            return (self.board._reader_dispatch_ready()
                    and (saves == 2 or saves == 1 and guard.in_flight(monotonic_ns())))

        self._wait("confirmed B1 pause", paused)
        require(self.controller.resume_commands(), "Resume refused")
        self._handoff("parked")

    def _lookup(self):
        self._wait("history result", lambda: self.history.pending is None)
        require(self.trace.events and not any(e.kind in ("error", "stale") for e in self.trace.events),
                "Failed D05 history lookup")

    def _array(self):
        timer = QTimer()
        timer.timeout.connect(lambda: self.trace.record("beat"))
        timer.start(5)
        try:
            self.history.start("idle")
            self._lookup()
            self._pickup()
            self._print()
            c = self.collector
            self._wait("return", lambda: self._idle(c.guard.index) and self.board._reader_dispatch_ready())
            require(c.idle[False][2] == c.guard.endpoints[c.guard.index], "Changed return origin")
            require(self.controller.drop_off_printer_head(0), "Return refused")
            self._handoff("returned")
            self._lookup()
            array_observer.finish_history(self.history, self._lookup)
            self._wait("withdrawal", lambda: self._idle(len(self.collector.route.commands)))
            self.capture.shutdown(clear=True)
        finally:
            timer.stop()

    def _reopen(self):
        from Model import ExperimentModel
        from .d04_link import UART_PROFILE

        original = self.app.model.experiment_model
        reopened = ExperimentModel(prof=UART_PROFILE)
        reopened.experiment_dir_path = str(self.app.folder / "experiments" / "reopen")
        reopened.update_all_paths()
        bundle = reopened.load_experiment(original.experiment_file_path, original.experiment_dir_path)
        require(bundle.valid, "Water experiment could not reopen")
        return array_observer.snapshot(reopened)

    def run(self, worker, grant, result, ask):
        """Use the worker's four bound confirmations. A failure never initiates shutdown."""
        require(worker.adapter is self.capture and not self.link._spent and self.board._gripper_ack_required
                and not self.app.model.machine_model.motors_are_homed() and not self.board._transport_ready,
                "Expected fresh Water worker")

        def review(prompt):
            def service():
                worker.check()
                if prompt["stage"] != "fixture":
                    self._service()
            decision = ask(prompt, service)
            if decision is not None and prompt["stage"] != "fixture":
                # A click is not evidence of a drained stream. Re-observe both
                # halves after the answer, while confirmation still blocks TX.
                c = self.collector
                index = c.guard.index
                c.idle.clear()
                self._wait("post-review status", lambda: self._idle(index), 2.5)
                require(c.idle[False][2] == c.guard.endpoints[index], "Position changed during review")
            return decision

        try:
            worker.connect(self, grant, result, self.app, review)
            require(worker.confirmations is not None, "Missing operator checks")
            for step in d04_session.START:
                self._stage(step)
            self.capture.water()
            self._array()
            for step in d04_session.END:
                self._stage(step)
            self.board.disconnect_board()
            self._wait("BYE_DONE and reader exit", lambda: self.capture.closed and not self.link.is_open
                       and not self.link.reader.isRunning() and self.board.ser is None
                       and not self.board._pending_acks and not self.app.model.machine_model.machine_connected, 5)
            saved = self._reopen()
            require(saved.decode() == self.collector.parked.decode(), "Reopened progress differs")
            return self.collector.route, self.trace.events, saved
        except BaseException as exc:
            if self.link._spent:
                self.link.quiesce(exc)
            raise
        finally:
            self.board.require_gripper_confirmation.disconnect(self._prompt)
            self.controller.error_occurred_signal.disconnect(self._refused)
