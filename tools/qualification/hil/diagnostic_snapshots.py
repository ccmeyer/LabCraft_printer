"""Capture and replay optional Production diagnostic checkpoints on the app's existing reader."""
import re


IMAGE = "a41e6a4e9876063b85e4b3d757b1f346ea32b3a40b8024f18fae604965cfb62d"
STAMP = "Dec 25 2026 22:28:34"
M56_IMAGE = "4a43a6b3e47b273169e29d291458c58e5f1da3cc1a95b0151ffa72a036a309b3"
M56_STAMP = "Dec 25 2026 23:44:57"
MAX_EXPORT = 16 * 1024  # A single v5 report fits one bounded telemetry row.
ARRAY_STAGES = ("homed", "prepared", "held", "calibrated", "printed", "returned", "parked")


def require_checkpoints(summary):
    """Verify the seven full captures after a run, independently of the trial verdict."""
    try:
        report, mcu = summary["diagnostics"], summary["mcu"]
        measured = mcu["measured"]
        stages = report["stages"]
        boot = report["boot_witness"]
        if (summary["array_diagnostics"] != "checkpoints" or summary["coverage"] != "complete"
                or report["coverage"] != "complete" or report["issues"]
                or mcu["coverage"] != "complete" or mcu["image"] != M56_IMAGE
                or not boot or boot != measured["boot"]
                or [s["stage"] for s in stages] != list(ARRAY_STAGES)):
            raise ValueError("Incomplete or unbound Water96 checkpoints")
        # Calibration is finished before Start. Return and park add no pulses.
        imaging = mcu["comparison"]["imaging_pairs"]
        total = mcu["comparison"]["expected_starts_per_port"]
        for row, count in zip(stages, (0, 0, 0, imaging, total, total, total)):
            if (row["ack"] != "accepted" or row["mode"] != "full" or not row["stack_words"]
                    or row["boot"] != boot or row["generation"] != measured["generation"]
                    or row["window"]["sequence"] != 0 or row["starts"] != [count, count]):
                raise ValueError("Unexpected Water96 checkpoint at " + row["stage"])
        return stages
    except (KeyError, TypeError, IndexError) as exc:
        raise ValueError("Missing Water96 checkpoint evidence") from exc


class SessionExport:
    """The log thread collects bytes. The Qt owner publishes once after reader stop."""

    def __init__(self, *, image=IMAGE, record=None):
        self.image = image
        self.record = record
        self.device = self.vid_pid = self.issue = None
        self.goodbye = self.finished = self.stopped = False
        self.data = bytearray()

    def opened(self, identity):
        if self.device is not None:
            self.issue = "multiple_log_readers"
        self.device = getattr(identity, "system_device", None)
        self.vid_pid = getattr(identity, "vid_pid", None)

    def feed(self, line):
        if b"[Diag]" in line:
            # Publish on arrival so a later MCU reset need not erase a stage.
            # Never merge an incomplete intermediate report with [Perf].
            if self.image == M56_IMAGE and self.record:
                try:
                    valid = len(line) <= 512 and re.fullmatch(rb"\[Diag\] [ -~]+\r?\n", line)
                    self.record("diagnostic_line", dict(
                        image=self.image, device=self.device, vid_pid=self.vid_pid,
                        text=line.decode("ascii") if valid else None))
                except Exception:
                    pass  # observations never interrupt the serial reader
            return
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
        return dict(image=self.image, device=self.device, vid_pid=self.vid_pid, goodbye=self.goodbye,
                    stopped=self.stopped, issue=self.issue, text=self.data.decode("ascii"))


def _check(condition, issue):
    if not condition:
        raise ValueError(issue)


def _decode(lines, sequence, mode, hello, boot, origin, uncertain):
    """Verify a frozen live report. No shutdown fields or physical credit claims."""
    from tools.pressure_performance_log import INTERVALS, TASKS, HOME_TASKS
    from . import peaks, replay

    source = iter(lines)

    def take(pattern):
        body = next(source, "")
        match = re.fullmatch(pattern, body)
        _check(match, "invalid_or_missing_line")
        values = tuple(int(s) for s in match.groups())
        _check(all(v <= 0xffffffff for v in values), "invalid_counter")
        return values

    generation, observed, ms, window, since, flags = take(
        rf"begin v=1 id={hello} generation=(\d+) boot=(\d+) mode={mode} ms=(\d+) window=(\d+) since=(\d+) flags=(\d+)")
    _check(observed and generation and (boot is None or (observed == boot and generation == 2)), "session_mismatch")
    _check(not flags, "recorder_flags")
    unknown_origin = window in uncertain and mode != "reset"
    if mode == "reset":
        _check((window, since) == (sequence, ms), "reset_mismatch")
    elif unknown_origin:
        _check(since <= ms, "window_mismatch")
    else:
        _check((window, since) == (origin.get("sequence", 0), origin.get("ms", 0)) and since <= ms,
               "window_mismatch")
    heap, minimum, tasks, copy, scan = take(r"memory heap=(\d+) minimum=(\d+) tasks=(\d+) copy_us=(\d+) scan_us=(\d+)")
    _check(0 < minimum <= heap <= 54272 and tasks <= 24 and bool(tasks) == (mode == "full")
           and bool(scan) == bool(tasks), "memory_inventory")
    counters = dict(starts=[], sent=[], rejects=[], samples={})
    delta = dict(starts=[], sent=[], rejects=[], samples={})
    holds = []
    for i in range(2):
        values = take(rf"port={i} starts=(\d+),(\d+) sent=(\d+),(\d+) rejects=(\d+),(\d+) holds="
                      r"(\d+),(\d+),(\d+),(\d+),(\d+),(\d+),(\d+)")
        for j, key in enumerate(("starts", "sent", "rejects")):
            counters[key].append(values[2*j])
            delta[key].append(values[2*j+1])
        holds.append(list(values[6:]))
    intervals = {}
    for key in INTERVALS:
        n, recent, maximum = take(rf"{key} n=(\d+),(\d+) max_us=(\d+)")
        _check(n or not maximum, "timing_without_observations")
        counters["samples"][key], delta["samples"][key] = n, recent
        intervals[key] = dict(n=n, max_us=maximum)
    baseline = counters if mode == "reset" else origin
    if unknown_origin:
        _difference(counters, delta)  # Reported interval cannot exceed the lifetime counters.
        delta = dict(issue="unverified_reset")
    else:
        _check(delta == _difference(counters, baseline), "interval_count_mismatch")
    stack = {}
    allocations = peaks.STACK_WORDS | {"FlashMon": 512}
    for _ in range(tasks):
        match = re.fullmatch(r"stack (.{1,15}) words=([1-9]\d{0,4})", next(source, ""))
        _check(match and match[1] in allocations and match[1] not in stack
               and int(match[2]) <= allocations[match[1]], "invalid_stack")
        stack[match[1]] = int(match[2])
    _check(not tasks or set(stack) - {"FlashMon"} in (TASKS, TASKS | HOME_TASKS), "incomplete_task_inventory")
    cost, duration = take(r"end line_us=(\d+) elapsed_ms=(\d+)")
    _check(next(source, None) is None and duration <= 1500, "invalid_end")
    review = peaks.screen_memory(dict(generation=generation, stack_words=stack, minimum_heap_bytes=minimum),
                                 allocations=allocations)
    maxima, warnings = replay.screen_timing(dict(intervals=intervals), {}, synthetic=True)
    return dict(generation=generation, boot=observed, ms=ms, **counters, holds=holds,
                window=dict(sequence=window, since_ms=since, **delta), timing_max_us=maxima,
                stack_words=stack, heap_bytes=heap, minimum_heap_bytes=minimum,
                overhead=dict(copy_us=copy, scan_us=scan, line_us=cost, elapsed_ms=duration),
                review=review + warnings)


def _difference(current, previous):
    change = {k: [v - p for v, p in zip(current[k], previous.get(k, [0, 0]))]
              for k in ("starts", "sent", "rejects")}
    change["samples"] = {k: v - previous.get("samples", {}).get(k, 0) for k, v in current["samples"].items()}
    _check(all(x >= 0 for k in ("starts", "sent", "rejects") for x in change[k])
           and all(x >= 0 for x in change["samples"].values()), "counter_regression")
    return change


def _consistent_with_final(row, final):
    """A valid checkpoint is a prefix of the same lifetime recorder."""
    return (row["boot"] == final["boot"] and row["generation"] == final["generation"]
            and row["ms"] <= final["elapsed_ms"] and row["minimum_heap_bytes"] >= final["minimum_heap_bytes"]
            and all(x <= y for k in ("starts", "sent", "rejects") for x, y in zip(row[k], final[k]))
            and all(x <= y for a, b in zip(row["holds"], final["holds"]) for x, y in zip(a, b))
            and all(n <= final["intervals"][k]["n"]
                    and row["timing_max_us"].get(k, 0) <= final["intervals"][k]["max_us"]
                    for k, n in row["samples"].items()))


class SnapshotReplay:
    """Bounded request/ACK and logger join. The two UARTs can arrive in either order."""

    def __init__(self):
        self.requests = {}
        self.issues = set()
        self.device = None

    def observe(self, row, binding):
        try:
            if row["kind"] == "diagnostic_skipped":
                stage = row.get("stage")
                _check(isinstance(stage, str) and len(stage) <= 64 and stage.isprintable(), "invalid_request")
                if len(self.issues) < 16:
                    self.issues.add(f"skipped {stage}")
                return
            if row["kind"] == "diagnostic_line":
                text = row.get("text")
                match = isinstance(text, str) and len(text) <= 512 and re.fullmatch(
                    r"\[Diag\] (\d{1,10}) (\d{1,2}) ([ -~]+)\r?\n", text)
                _check(match, "invalid_framing")
                request = self.requests.get(int(match[1]))
                _check(request is not None, "orphan_line")
                lines = request["lines"]
                if (len(lines) >= 40 or int(match[2]) != len(lines)
                        or row.get("image") != M56_IMAGE or row.get("vid_pid") != "10c4:ea60"
                        or not isinstance(row.get("device"), str)
                        or not re.fullmatch(r"/dev/ttyUSB[0-9]{1,3}", row["device"])
                        or self.device not in (None, row["device"])):
                    request["error"] = "invalid_capture"
                else:
                    self.device = row["device"]
                    lines.append(match[3])
                return
            seq = row.get("sequence")
            _check(type(seq) is int and 0x80000000 <= seq <= 0xffffffff, "invalid_sequence")
            _check(binding.acknowledged and binding.hello_count == 1 and type(row.get("epoch")) is int
                   and row["epoch"] == binding.epoch, "wrong_epoch")
            if row["kind"] == "diagnostic_request":
                _check(len(self.requests) < 16 and seq > max(self.requests, default=0), "unexpected_request")
                stage = row.get("stage")
                _check(isinstance(stage, str) and len(stage) <= 64 and stage.isprintable()
                       and row.get("mode") in ("full", "light", "reset"), "invalid_request")
                self.requests[seq] = dict(stage=stage, mode=row["mode"], lines=[], result="missing_ack")
            else:
                request = self.requests.get(seq)
                _check(request and request["result"] == "missing_ack" and
                       row.get("result") in ("accepted", "busy", "timeout", "unavailable"), "unexpected_ack")
                request["result"] = row["result"]
        except ValueError as exc:
            self.issues.add(str(exc))

    def report(self, host, binding, boot=None):
        stages, previous, last_stack, origin = [], {}, {}, {}
        uncertain = set()
        if host["coverage"] != "complete":
            self.issues.add("incomplete_trace")
        if binding.hello_count != 1 or binding.issues.intersection(
                {"unexpected_hello_ack", "invalid_regulator_session", "transport_epoch_mismatch", "activity_after_summary"}):
            self.issues.add("ambiguous_transport")
        for seq, item in self.requests.items():
            stage = dict(sequence=seq, stage=item["stage"], mode=item["mode"], ack=item["result"])
            stages.append(stage)
            try:
                _check(item["result"] == "accepted", item["result"])
                _check("error" not in item, item.get("error"))
                row = _decode(item["lines"], seq, item["mode"], binding.hello_seq, boot, origin, uncertain)
                final = host.get("mcu", {}).get("measured")
                if final:
                    _check(_consistent_with_final(row, final), "shutdown_counter_mismatch")
                if row["window"].get("issue"):
                    self.issues.add("unverified_reset")
                if previous:
                    _check(all(row[k] == previous[k] for k in ("generation", "boot"))
                           and row["ms"] >= previous["ms"], "session_discontinuity")
                    _check(row["minimum_heap_bytes"] <= previous["minimum_heap_bytes"]
                           and all(row["timing_max_us"].get(k, 0) >= v for k, v in previous["timing_max_us"].items()),
                           "counter_regression")
                    row["change"] = dict(since=previous["stage"], elapsed_ms=row["ms"] - previous["ms"],
                                         **_difference(row, previous))
                if row["stack_words"] and last_stack:
                    row["change"].update(stack_since=last_stack["stage"], stack_words={
                        k: v - last_stack["stack_words"][k] for k, v in row["stack_words"].items()
                        if k in last_stack["stack_words"] and v != last_stack["stack_words"][k]})
                stage.update(row)
                previous = stage
                if row["stack_words"]:
                    last_stack = stage
                if item["mode"] == "reset":
                    origin = stage
                    uncertain.clear()
            except ValueError as exc:
                if item["mode"] == "reset" and item["result"] != "busy":
                    uncertain.add(seq)
                self.issues.add(str(exc))
                stage["issue"] = str(exc)
        return dict(schema="diagnostic-snapshots-v1", physical_qualification=False,
                    coverage="partial" if self.issues else "complete", issues=sorted(self.issues),
                    device=self.device, boot_witness=boot, stages=stages)
