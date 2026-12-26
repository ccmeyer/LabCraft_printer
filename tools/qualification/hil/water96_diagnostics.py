"""Water96 observations from the app-owned CP2102. No command or recovery authority."""

import re


IMAGE = "a41e6a4e9876063b85e4b3d757b1f346ea32b3a40b8024f18fae604965cfb62d"
STAMP = "Dec 25 2026 22:28:34"
MAX_EXPORT = 16 * 1024  # A single v5 report fits one bounded telemetry row.


class SessionExport:
    """The log thread collects bytes. The Qt owner publishes once after reader stop."""

    def __init__(self):
        self.device = self.vid_pid = self.issue = None
        self.goodbye = self.finished = self.stopped = False
        self.data = bytearray()

    def opened(self, identity):
        if self.device is not None:
            self.issue = "multiple_log_readers"
        self.device = getattr(identity, "system_device", None)
        self.vid_pid = getattr(identity, "vid_pid", None)

    def feed(self, line):
        if self.issue:
            return
        if self.finished or len(self.data) + len(line) > MAX_EXPORT:
            self.issue = "extra_or_oversize_export"
        elif not re.fullmatch(rb"\[Perf\] [ -~]+\r?\n", line):
            self.issue = "invalid_export_line"
        else:
            self.data.extend(line)
            self.finished = bool(re.match(rb"\[Perf\] \d+ end ", line))

    def snapshot(self):
        return dict(image=IMAGE, device=self.device, vid_pid=self.vid_pid, goodbye=self.goodbye,
                    stopped=self.stopped, issue=self.issue, text=self.data.decode("ascii"))
