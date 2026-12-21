"""Exercise the real reset code with ordinary files in place of GPIO chips."""
import sys
from types import SimpleNamespace

import dfu_update as dfu


def fake_gpio(api, tmp_path, monkeypatch):
    trace = SimpleNamespace(handles=[], calls=[], fail=None, api=api)

    class Line:
        def __init__(self, owner, offset):
            self.owner = owner
            self.offset = offset

        def request(self, *, consumer, type, default_vals):
            acquire(self.offset, consumer, default_vals[0])

        def set_values(self, values):
            assert list(values) == [self.offset]
            self.set_value(values[self.offset])

        def set_value(self, value):
            trace.calls.append(("set", self.offset, value))
            if trace.fail == ("set", self.offset):
                raise OSError("write failed")

        def release(self):
            trace.calls.append(("release", self.offset))
            if trace.fail == ("release", self.offset):
                raise OSError("release failed")

    def acquire(offset, consumer, initial):
        trace.calls.append(("acquire", offset, consumer, initial))
        if trace.fail == ("request", offset):
            raise OSError("request failed")

    class Chip:
        def __init__(self, path):
            assert path == "gpiochip0"
            self.handle = (tmp_path / f"chip-{len(trace.handles)}").open("xb")
            trace.handles.append(self.handle)
            self.offset = None

        def get_line(self, offset):
            self.offset = offset
            if trace.fail == ("lookup", offset):
                raise OSError("lookup failed")
            return Line(self, offset)

        def request_lines(self, *, consumer, config):
            self.offset, = config
            acquire(self.offset, consumer, config[self.offset].output_value)
            return Line(None, self.offset)

        def close(self):
            trace.calls.append(("close", self.offset))
            self.handle.close()
            if trace.fail == ("close", self.offset):
                raise OSError("close failed")

    binding = SimpleNamespace(Chip=Chip, LINE_REQ_DIR_OUT=1)
    if api == 2:
        binding.line = SimpleNamespace(Direction=SimpleNamespace(OUTPUT=1), Value=SimpleNamespace(ACTIVE=1, INACTIVE=0))
        binding.LineSettings = SimpleNamespace
    monkeypatch.setitem(sys.modules, "gpiod", binding)
    monkeypatch.setattr(dfu, "time", SimpleNamespace(sleep=lambda seconds: trace.calls.append(("sleep", seconds))))
    return trace
