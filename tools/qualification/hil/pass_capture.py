"""Passive app array evidence, including repeated 0x59 reports."""

import json
from pathlib import Path

from .array_observer import snapshot


def attach_capture(controller, path, *, version=1):
    """Attach on the app thread. The session owner supplies a new, external path."""
    board = controller.machine
    if getattr(board, "_dispense_capture", None) is not None:
        raise ValueError("Dispense capture already attached")
    if type(version) is not int or version not in (1, 2):
        raise ValueError("Unsupported dispense capture version")
    capture = _Capture(controller, Path(path), version)
    board._dispense_capture = capture
    if board.reader is not None:
        board.reader.keep_dispense_raw = True
    return capture


class _Capture:
    def __init__(self, controller, path, version):
        from HostBlackBoxLog import EvidenceWriter, MAX_LOG_BYTES

        self.controller = controller
        self._version = version
        self._passes = 0
        self._between = False
        self.error = None
        self._index = 0
        self._sent = False
        self._completed = False
        # A whole reader burst may be delivered before the writer runs.
        self._writer = EvidenceWriter(max_pending=64)
        self._budget = MAX_LOG_BYTES
        self._file = path.open("xb")

    @property
    def unstarted(self):
        """The app has not begun a pass, even if no bytes have reached disk yet."""
        return not self.error and not self._file.closed and self._passes == self._index == 0

    def pass_boundary(self):
        """Record the settled first pass before the owner changes calibration."""
        from DispenseResult import observe_dispense

        board = self.controller.machine
        if getattr(board, "_dispense_capture", None) is self:
            observe_dispense(board, "boundary")

    def record(self, kind, *args):
        """Read the immutable checkpoint on Qt's stack, serialize it off-thread."""
        board = self.controller.machine
        if kind == "initial":
            if self._passes and not self._between:
                raise ValueError("Unexpected array pass")
            self._passes += 1
            self._between = False
            fields = dict(version=self._version, session=board._regulator_session,
                          frequency_hz=board._get_dispense_rate_hz())
        elif kind == "boundary":
            if self._version != 2 or self._passes != 1 or self._between or self._completed:
                raise ValueError("Unexpected pass boundary")
            self._between = True
            fields = {}
        elif not self._index or (self._between and kind != "receipt"):
            if self._version == 2:
                if kind in ("credit", "completed"):
                    raise ValueError("Array progress outside a captured pass")
                if kind == "write":
                    from Machine_FreeRTOS import CMD_MAP, Command, parse_tlvs

                    frame, _ = args
                    if (frame[2] == CMD_MAP["DISPENSE"]
                            and parse_tlvs(frame[4:-2]).get(Command.TAG_P3) != bytes(4)):
                        raise ValueError("Tracked dispense outside a captured pass")
            return  # Ignore setup, including untracked calibration pulses.
        elif kind == "write":
            from Machine_FreeRTOS import CMD_MAP

            frame, written = args
            if frame[2] == CMD_MAP["DISPENSE"]:
                kind = "send"
                self._sent = True
            elif not self._completed and frame[2] in (CMD_MAP["PAUSE"], CMD_MAP["RESUME"]):
                kind = "control"
            else:
                return
            if self._completed or written != len(frame):
                raise ValueError("Unexpected or incomplete array write")
            fields = dict(frame=bytes(frame).hex())
        elif kind == "receipt":
            if not self._sent:
                return
            data, = args
            if not data["Dispense_result"]:
                raise ValueError("Ambiguous dispense result")
            fields = dict(raw=data["__host_dispense_raw"], counters=[
                data.get(key) for key in ("Current_command", "Last_completed", "Last_accepted", "Last_retired")
            ])
        elif kind == "credit":
            well, stock, count = args
            fields = dict(well=well, stock=stock, count=count)
        elif kind == "completed":
            self._completed = True
            fields = {}
        else:
            raise ValueError("Unknown dispense event")

        row = dict(index=self._index, kind=kind, **fields)
        experiment = self.controller.model.experiment_model
        saved = None if kind in ("control", "receipt") else snapshot(experiment)
        calibrations = None
        if self._version == 2 and kind in ("initial", "boundary"):
            calibrations = Path(experiment.execution_calibrations_file_path).read_bytes()
        self._writer.submit(lambda: self._write(row, saved, calibrations), {})
        self._index += 1

    def _write(self, row, saved, calibrations=None):
        try:
            if saved is not None:
                row["snapshot"] = {key: getattr(saved, key).decode("utf-8")
                                   for key in ("plan", "resume", "progress")}
            if calibrations is not None:
                row["calibrations"] = calibrations.decode("utf-8")
            data = (json.dumps(row, separators=(",", ":")) + "\n").encode()
            if self._file.tell() + len(data) > self._budget:
                raise OSError("Array trace full")
            if self._file.write(data) != len(data):
                raise OSError("Short array trace write")
            self._file.flush()
        except Exception as exc:
            self.error = type(exc).__name__

    def _finish(self):
        with self._file:
            if self.error is None:
                self._write(dict(index=self._index, kind="end"), None)

    def close(self):
        """Detach at app exit. Lost evidence must never receive an end marker."""
        board = self.controller.machine
        if getattr(board, "_dispense_capture", None) is not self:
            return
        board._dispense_capture = None
        if board.reader is not None:
            board.reader.keep_dispense_raw = False
        ticket = {}
        try:
            self._writer.submit(self._finish, ticket)
        except Exception as exc:
            self.error = type(exc).__name__
        if not self._writer.wait(timeout=1):
            self.error = "Evidence writer still busy at shutdown"
        elif not ticket:  # The writer refused the finalization job.
            self._file.close()
        elif ticket["state"] == "failed":
            self.error = ticket["error"]
