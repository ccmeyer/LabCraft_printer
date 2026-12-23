"""D04 application I/O. An owner supplies the transport and per-write guard.

No serial factory default, Pi entry point, fallback connection or cleanup command.
"""
from functools import wraps
from threading import get_ident
from time import monotonic_ns

from PySide6.QtCore import QObject, Slot
import Machine_FreeRTOS as mcu

from ..app_mcu_suite import PORT, UART_PROFILE
from . import array_observer, d04, d04_session
from .batch import require
from .d04_capture import Collector


def _check_port(raw):
    require(raw.is_open is True and raw.name == raw.port == PORT and raw.baudrate == 115200
            and raw.exclusive is True and raw.timeout == .1 and raw.write_timeout == .25,
            "Unexpected D04 serial connection")


class ApplicationLink(QObject):
    """One disposable controller, its reader and one guarded serial stream."""

    def __init__(self, controller, profile, geometry, trace, history, watch):
        super().__init__()
        self.controller = controller
        self.board = controller.machine
        self.trace = trace
        self.history = history
        self.thread_id = get_ident()
        self.reader = mcu.SerialReader(self)
        collector = Collector(trace, controller, profile, controller.configuration_safety_guard,
                              self.reader, self.board._next_ctl_seq32, geometry=geometry)
        self.capture = d04_session.Adapter(collector, self.board._next_ctl_seq32, watch)
        self._port = self._transmit = None
        self._spent = self._busy = self._stopping = False
        self._observe_progress()
        self.reader.status_received.connect(self._status)
        self.reader.ackReceived.connect(self._ack)
        self.reader.resetReportReceived.connect(self._reset)
        self.reader.readerStopped.connect(self._stopped)

    def _observe_progress(self):
        c = self.controller
        experiment = c.model.experiment_model
        save = c._record_array_progress

        @wraps(save)
        def progress(**values):
            self.trace.record("saving", values["well_id"])
            result = save(**values)
            if result is not False:
                self.trace.record("saved", array_observer.snapshot(experiment))
            return result

        c._record_array_progress = progress
        for well in c.model.well_plate.get_all_wells_with_reactions():
            def credit(stock, count, name=well.well_id, original=well.record_stock_print):
                self.trace.record("credit", (name, stock, count))
                return original(stock, count)
            well.record_stock_print = credit

    def bind(self, port, transmit):
        require(not self._spent and port.is_open and callable(transmit), "Unavailable D04 port")
        self._spent = True
        self._port, self._transmit = port, transmit

    @property
    def name(self):
        return self._port.name

    @property
    def is_open(self):
        return self._port is not None and self._port.is_open

    @property
    def in_waiting(self):
        return self._port.in_waiting

    def read(self, size):
        # Runs in SerialReader. Never touch Qt models or the owner's DB here.
        raw = self._port.read(size)
        if raw:
            self.trace.record("read", (bytes(raw), self._port.in_waiting))
        return raw

    def write(self, frame):
        try:
            require(get_ident() == self.thread_id and not self._stopping and self.is_open
                    and self.board.ser is self and self.board.reader is self.reader, "D04 link changed")
            if frame[2] == mcu.CMD_MAP["DISPENSE"] and not self._busy:
                self._busy = True
                self.history.start("busy")
            count = self._transmit(bytes(frame), self._port.write)
            require(count == len(frame), "Incomplete D04 write")
            return count
        except (Exception, KeyboardInterrupt) as exc:
            self.capture.collector.stop(exc)
            raise

    def flush(self):
        try:
            self._port.flush()
        except Exception as exc:
            self.capture.collector.stop(exc)
            raise

    def cancel_read(self):
        if self.is_open and hasattr(self._port, "cancel_read"):
            self._port.cancel_read()

    def close(self):
        if self.is_open:
            self._port.close()

    def _deliver(self, row, handler):
        if self._stopping:
            return
        try:
            self.capture.delivery(row)
            handler(row)
        except (Exception, KeyboardInterrupt) as exc:
            # Do not allow Qt to swallow the first refusal and continue dispatch.
            self.capture.collector.stop(exc)

    @Slot(dict)
    def _status(self, row):
        self._deliver(row, self.board.update_status)

    @Slot(dict)
    def _ack(self, row):
        self._deliver(row, self.board._on_any_ack)

    @Slot(dict)
    def _reset(self, row):
        self.capture.collector.stop("Unexpected board reset during D04")

    @Slot(dict)
    def _stopped(self, info):
        if not self._stopping and not self.capture.closed:
            self.capture.collector.stop("D04 reader stopped")
        self.board._on_serial_reader_stopped(info)

    def quiesce(self, reason):
        """Stop the host only. Never call disconnect_board on an uncertain grip."""
        self._stopping = True
        self.capture.collector.stop(reason)
        self.board._cancel_pending_acks()
        self.board.stop_execution_timer()
        self.board._gripper_idle_timer.stop()
        self.board._regulator_timer.stop()
        self.board._stop_mcu_response_watchdog()
        if self.history.pending:
            self.history.cancel()
        self.reader.request_stop()
        require(self.reader.wait_for_stop(mcu.READER_STOP_FALLBACK_WAIT_MS), "D04 reader still running")
        self.close()
        self.require_quiescent()

    def require_quiescent(self):
        require(self._stopping and self._spent and self.capture.collector.failure
                and not self.reader.isRunning() and not self.is_open and not self.board._pending_acks
                and self.board.ser in (None, self) and self.board.reader in (None, self.reader)
                and not self.board._gripper_idle_timer.isActive() and not self.board._regulator_timer.isActive()
                and self.history.pending is None, "D04 application still active")


class ApplicationMachine(mcu.Machine):
    """Use the app's connect, HELLO, command queue and timers with an injected owner."""

    def __init__(self, model, *, black_box_log_dir, serial_factory):
        super().__init__(model, profile=UART_PROFILE, serial_factory=self._open_water,
                         black_box_log_dir=black_box_log_dir)
        self._factory = serial_factory
        self._link = self._worker = None
        self.status_dispatch = False
        self._open_attempted = False

    def _reader_dispatch_ready(self, *, require_empty_buffer=False, snapshot=None):
        if self.status_dispatch and not require_empty_buffer and snapshot is None:
            # Keep disk and claim checks away from the next 50 ms status.
            # Defer queued work before send begins, never retry a write.
            if self.reader is None or self._link is None:
                return False
            rx = self.reader.receive_snapshot()
            guard = self._link.capture.collector.guard
            if guard and guard.awaiting_position and guard.control != 1:
                return False
            if (self._pending_acks or rx["kind"] != "status" or rx["monotonic_ns"] is None
                    or not 0 <= monotonic_ns() - rx["monotonic_ns"] < 20_000_000):
                return False
            require_empty_buffer = True
        return super()._reader_dispatch_ready(require_empty_buffer=require_empty_buffer, snapshot=snapshot)

    def connect_water(self, link, worker):
        from .d04_attended import Worker

        require(isinstance(worker, Worker) and self._link is None and self.ser is None
                and self.reader is None and link.board is self
                and worker.adapter is link.capture, "Expected fresh D04 child")
        self._link, self._worker = link, worker
        try:
            worker.check()
            self.connect_board(PORT)
            require(link.is_open and self.reader is link.reader and self.ser is link
                    and link.capture.collector.failure is None and len(link.capture.replies) == 1,
                    "D04 connection failed")
        except (Exception, KeyboardInterrupt) as exc:
            if link._spent:
                link.quiesce(exc)
            else:
                link.capture.collector.stop(exc)
            raise

    def _open_water(self, port, baud, **options):
        link, worker = self._link, self._worker
        require(link is not None and not link._spent and not self._open_attempted
                and port == PORT and baud == 115200 and options == dict(exclusive=True, timeout=.1),
                "Unexpected D04 serial request")
        self._open_attempted = True
        geometry = link.capture.collector.geometry
        raw = None

        def check():
            require(link is self._link and worker is self._worker and link.controller.machine is self
                    and self.model is link.controller.model and not link.capture.collector.failure
                    and link.controller.machine_data_paths.machine_uuid == geometry.machine_uuid,
                    "D04 machine identity changed")
            if worker.confirmations is not None:
                worker.confirmations.check_open()
            else:
                require(not self.status_dispatch and not hasattr(self, "development"),
                        "Missing D04 fixture confirmation")
                d04.check_fixture(link.controller)
                geometry.check_model(link.controller)
            worker.check()

        def attach():
            nonlocal raw
            check()
            raw = self._factory(port, baud, **options, write_timeout=.25)
            _check_port(raw)
            check()
            link.bind(raw, transmit)

        def transmit(frame, write):
            def checked_write(data):
                require(link._port is raw, "D04 port replaced")
                _check_port(raw)
                return write(data)
            return worker.transmit(frame, checked_write)

        # Commit no new authority. Serialize the sole open with revocation,
        # rechecking contact and the original fixture before any reader starts.
        try:
            worker.permit.write(attach)
        except BaseException:
            if raw is not None:
                raw.close()
            raise
        return link

    def begin_reader_thread(self):
        require(self._link is not None and self.ser is self._link and self.reader is None,
                "D04 reader replacement")
        self.reader = self._link.reader
        self._begin_evidence_generation(self.reader.generation)
        self.reader.start()

    def _hello_timeout(self):
        self._link.capture.collector.stop("D04 HELLO timed out")

    def reset_mcu_board(self):
        raise ValueError("No board reset in a D04 application session")
