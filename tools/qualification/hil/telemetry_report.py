"""Summarize retained host telemetry without starting the app or opening a device."""
from collections import Counter, defaultdict
from hashlib import sha256
import json
import math
from pathlib import Path
import re
from statistics import median

from ..app_pressure_report import AMBIENT


MAX_BYTES = 64 * 1024 * 1024
MAX_LINE_BYTES = 64 * 1024
MAX_ROWS = 250_000
_MAX_GROUPS = 32
_NS_PER_MS = 1_000_000
# Existing D04 and dry regulator observation band, in device counts. The
# first observed return to this band is not sustained regulation or settling.
_PRESSURE_BAND_COUNTS = 44
_CHANNELS = (("print", "Pressure_P", "Tar_print"), ("refuel", "Pressure_R", "Tar_refuel"))
_EVENTS = frozenset({"status", "command", "sample", "imager", "credit", "log", "fault",
                     "stall", "status_delay", "stage"})
_STATUS_COUNTERS = ("Current_command", "Last_completed", "Last_accepted", "Last_retired", "cmd_depth",
                    "Pause_after_seq32")
_TIMINGS = (
    "queued_to_sent_ms", "sent_to_accepted_ms", "sent_to_completed_ms", "executing_to_completed_ms",
)
_MCU_FAULT = re.compile(r"\b(?:faults?|watchdog)\b", re.IGNORECASE)
_MCU_STALL = re.compile(r"\bstall(?:s|ed)?\b", re.IGNORECASE)


def _uint(value, upper=2**63 - 1):
    return type(value) is int and 0 <= value <= upper


def _number(value):
    return type(value) in (float, int) and -(2**63) <= value <= 2**63


def _label(value, limit=128):
    return isinstance(value, str) and 0 < len(value) <= limit and value.isprintable()


def _require(condition):
    if not condition:
        raise ValueError("malformed telemetry")


def _unique(pairs):
    value = dict(pairs)
    _require(len(value) == len(pairs))
    return value


def _finite(text):
    value = float(text)
    _require(math.isfinite(value))
    return value


def _reject_constant(_):
    raise ValueError("nonfinite telemetry")


def _distribution(values, reason):
    if not values:
        return dict(count=0, median=None, p95=None, max=None, unavailable_reason=reason)
    ordered = sorted(values)
    return dict(count=len(ordered), median=median(ordered),
                p95=ordered[math.ceil(0.95 * len(ordered)) - 1], max=ordered[-1])


def _group(groups, name):
    return name if name in groups or len(groups) < _MAX_GROUPS else "other"


class _RecorderBinding:
    """Independent app observations for a single MCU recorder interval."""

    def __init__(self):
        self.hello_seq = self.epoch = self.regulator_session = None
        self.hello_count = 0
        self.acknowledged = False
        self.chunks = [0, 0]
        self.trains = []
        self.imaging_pairs = 0
        self.credits = {}
        self.by_number = {}
        self.issues = set()

    def observe(self, row):
        kind = row["kind"]
        if kind == "hello":
            self.hello_count += 1
            if self.hello_count > 1:
                self.issues.add("multiple_hello")
                return
            seq = row.get("hello_seq")
            if _uint(seq, 0xffffffff) and seq and _uint(row.get("epoch")):
                self.hello_seq, self.epoch = seq, row["epoch"]
            session = row.get("regulator_session")
            if _uint(session, 0xffffffff) and session:
                self.regulator_session = session
            else:
                self.issues.add("invalid_regulator_session")
            return
        if kind in {"hello_ack", "status", "status_tail", "command", "imager", "credit"} and (
                not _uint(row.get("epoch")) or row["epoch"] != self.epoch):
            self.issues.add("transport_epoch_mismatch")
        if kind in {"command", "imager", "credit", "status_tail"} and not self.acknowledged:
            self.issues.add("activity_before_hello_ack")
        if kind == "hello_ack":
            seq = row.get("hello_seq")
            if self.acknowledged or not _uint(seq) or seq != self.hello_seq:
                self.issues.add("unexpected_hello_ack")
            else:
                self.acknowledged = True
        elif kind in {"status", "status_tail"}:
            if kind == "status_tail" and row.get("regulator_session") != self.regulator_session:
                self.issues.add("unbound_shutdown_status")
                return
            # Comm.cpp emits queue depth in chunk 0 and X position in chunk 1.
            depth, position = _uint(row.get("cmd_depth")), type(row.get("X")) is int
            if depth == position:
                self.issues.add("unknown_status_chunk")
            else:
                self.chunks[int(position)] += 1
        elif kind == "command":
            self._command(row)
        elif kind == "credit":
            if row["well"] in self.credits or len(self.credits) >= 96:
                self.issues.add("unexpected_credit")
            else:
                self.credits[row["well"]] = row["count"]
        elif kind == "imager":
            # Each nonzero trigger queues a BOTH train. Frame retries can
            # trigger again, so count attempts rather than selected frames.
            pairs = row.get("requested_droplet_count")
            complete = (row["reason"] == "acknowledged" and row.get("trigger_high_ns") is not None
                        and row.get("ack_seen_ns") is not None)
            if not complete:
                self.issues.add("unconfirmed_trigger")
            if not _uint(pairs, 1):
                self.issues.add("unknown_imaging_count")
            elif pairs and row.get("trigger_high_ns") is not None:
                # Calibration may trigger hundreds of single-pair trains.
                self.imaging_pairs += pairs
        elif kind == "fault" or (kind == "stage" and row["stage"] in {"failed", "cleanup_failed", "refused"}):
            self.issues.add("interrupted")

    def _train(self, number, pairs, tracked):
        if len(self.trains) >= 256:
            self.issues.add("train_limit")
            return
        train = dict(command_number=number, pairs=pairs, tracked=tracked, completed=False)
        self.trains.append(train)
        self.by_number[number] = train

    def _command(self, row):
        name, event, number = row["command_type"], row["event"], row["command_number"]
        if name != "DISPENSE":
            if name.startswith("DISPENSE") and event == "sent":
                self.issues.add("unsupported_dispense")
            return
        train = self.by_number.get(number)
        if event == "sent":
            pairs, tracked = row.get("pairs"), row.get("tracked")
            if train or not number or not _uint(pairs, 1000) or not pairs or type(tracked) is not bool:
                self.issues.add("ambiguous_dispense")
            else:
                self._train(number, pairs, tracked)
        elif event == "completed":
            if train is None or train["completed"]:
                self.issues.add("unmatched_completion")
            else:
                train["completed"] = True
        elif event in {"canceled", "requeued"}:
            self.issues.add("interrupted_dispense")

    def report(self, complete):
        if not complete:
            self.issues.add("incomplete_telemetry")
        if not self.acknowledged:
            self.issues.add("missing_confirmed_hello")
        if not all(self.chunks):
            self.issues.add("missing_status_chunk")
        if any(not train["completed"] for train in self.trains):
            self.issues.add("incomplete_train")
        return dict(hello_seq=self.hello_seq, hello_count=self.hello_count, regulator_session=self.regulator_session,
                    status_chunks=self.chunks, imaging_pairs=self.imaging_pairs, credits=self.credits,
                    trains=self.trains, issues=sorted(self.issues))


class _Replay:
    def __init__(self):
        self.rows = Counter()
        self.epoch = None
        self.status_at = None
        self.status_gaps = []
        self.rx_latency = []
        self.stack_count = 0
        self.stack_min = None
        self.raw_pressure_errors = defaultdict(list)
        self.psi_errors = defaultdict(list)
        self.excursions = {}
        self.pressure_returns = defaultdict(list)
        self.commands = {}
        self.command_groups = {}
        self.credit_allocations = set()
        self.droplets = 0
        self.credit_gaps = []
        self.credit_at = self.credit_epoch = None
        self.ack_timings = []
        self.imager_indexed = self.imager_retries = self.imager_pending = self.trigger_failures = 0
        self.imager_reasons = Counter()
        self.frame_reasons = Counter()
        self.stalls = []
        self.delayed_frame_ages = []
        self.fault_reasons = Counter()
        self.fault_logs = self.stall_logs = 0
        self.stages = Counter()
        self.last_stage = None

    def record(self, row):
        kind = row["kind"]
        if kind in _EVENTS:
            getattr(self, kind)(row)
            self.rows[kind] += 1
        else:
            self.rows["other"] += 1

    def _transport(self, epoch):
        _require(_uint(epoch))
        if epoch != self.epoch:
            self._end_intervals()
            self.epoch = epoch

    def _end_intervals(self):
        self.status_at = None
        self.credit_at = self.credit_epoch = None
        self.commands.clear()
        self.excursions.clear()

    def status(self, row):
        at = row["monotonic_ns"]
        latency = row.get("rx_to_main_thread_ms")
        stack = row.get("Orch_stack_hwm_words")
        _require(_uint(at) and at <= row["t_ns"])
        _require(latency is None or (_number(latency) and latency >= 0))
        _require(stack is None or _uint(stack, 65535))
        _require(all(row.get(key) is None or _uint(row[key], 2**32 - 1) for key in _STATUS_COUNTERS))
        _require(all(row.get(key) is None or type(row[key]) is bool
                     for key in ("Transport_paused", "Pause_watermark_reached")))
        for _, measured, target in _CHANNELS:
            _require(all(row.get(key) is None or _uint(row[key], 65535) for key in (measured, target)))
        self._transport(row["epoch"])
        if self.status_at is not None:
            _require(at >= self.status_at)
            self.status_gaps.append((at - self.status_at) / _NS_PER_MS)
        self.status_at = at
        if latency is not None:
            self.rx_latency.append(latency)
        if stack:  # A default-zero status is not a stack measurement.
            self.stack_count += 1
            self.stack_min = stack if self.stack_min is None else min(stack, self.stack_min)
        for channel, measured_key, target_key in _CHANNELS:
            measured, target = row.get(measured_key), row.get(target_key)
            excursion = self.excursions.get(channel)
            if excursion and target is not None and target != excursion[0]:
                self.excursions.pop(channel)
                excursion = None
            if measured is None or target is None:
                # The alternating position row typically has neither field.
                # A pressure value with unknown target breaks the observed interval.
                if measured is not None:
                    self.excursions.pop(channel, None)
                continue
            error = abs(measured - target)
            self.raw_pressure_errors[channel].append(error)
            if target < AMBIENT:
                # Vacuum workloads use a different reference. Report their
                # raw deviation but omit them from the non-vacuum timing.
                self.excursions.pop(channel, None)
                continue
            if error > _PRESSURE_BAND_COUNTS:
                self.excursions.setdefault(channel, (target, at))
            elif excursion:
                self.pressure_returns[channel].append((at - excursion[1]) / _NS_PER_MS)
                self.excursions.pop(channel)

    def command(self, row):
        number, name, event = row["command_number"], row["command_type"], row["event"]
        at = row["observed_monotonic_ns"]
        _require(_uint(number, 2**32 - 1) and _uint(at) and at <= row["t_ns"])
        _require(_label(name, 64) and _label(event, 64))
        self._transport(row["epoch"])
        if number in self.commands:
            prior_name, previous_at, times = self.commands[number]
            _require(name == prior_name and at >= previous_at)
        else:
            times = {}
        group = _group(self.command_groups, name)
        counts, timings = self.command_groups.setdefault(group, (Counter(), defaultdict(list)))
        if event in {"queued", "sent", "accepted", "executing", "completed", "canceled", "requeued"}:
            counts[event] += 1
        else:
            counts["other"] += 1
        if event == "queued":
            times.setdefault("queued", at)
        elif event == "sent":
            if "first_sent" not in times:
                if "queued" in times:
                    timings["queued_to_sent_ms"].append((at - times["queued"]) / _NS_PER_MS)
                times["first_sent"] = at
            else:
                counts["additional_sends"] += 1
            times["sent"] = at
        elif event == "accepted":
            if "sent" in times:
                timings["sent_to_accepted_ms"].append((at - times.pop("sent")) / _NS_PER_MS)
        elif event == "executing":
            times.setdefault("executing", at)
        elif event == "requeued":
            times.pop("sent", None)
            times.pop("executing", None)
        elif event == "completed":
            for key, start in (("sent_to_completed_ms", "first_sent"), ("executing_to_completed_ms", "executing")):
                if start in times:
                    timings[key].append((at - times[start]) / _NS_PER_MS)
        if event in {"completed", "canceled"}:
            self.commands.pop(number, None)
        elif times:
            self.commands[number] = (name, at, times)

    def sample(self, row):
        for channel, _, _ in _CHANNELS:
            measured = row.get(f"{channel}_pressure_psi")
            target = row.get(f"target_{channel}_pressure_psi")
            _require(all(v is None or _number(v) for v in (measured, target)))
        connected = row.get("connected")
        _require(connected is None or type(connected) is bool)
        _require(row.get("epoch") is None or _uint(row["epoch"]))
        _require(row.get("unavailable") is None or _label(row["unavailable"]))
        if connected is False or row.get("unavailable"):
            return
        for channel, _, _ in _CHANNELS:
            measured = row.get(f"{channel}_pressure_psi")
            target = row.get(f"target_{channel}_pressure_psi")
            if measured is not None and target is not None:
                self.psi_errors[channel].append(abs(measured - target))

    def credit(self, row):
        well, stock, count = row["well"], row["stock"], row["count"]
        epoch, at = row.get("epoch"), row["t_ns"]
        _require(_label(well) and _label(stock, 512) and _uint(count) and count > 0)
        _require(epoch is None or _uint(epoch))
        if self.credit_at is not None and epoch is not None and epoch == self.credit_epoch:
            self.credit_gaps.append((at - self.credit_at) / _NS_PER_MS)
        self.credit_at, self.credit_epoch = at, epoch
        self.credit_allocations.add((well, stock))
        self.droplets += count

    def imager(self, row):
        reason, frame = row["reason"], row.get("frame_reason")
        attempt = row.get("attempt_index")
        trigger, ack = row.get("trigger_high_ns"), row.get("ack_seen_ns")
        _require(_label(reason, 64) and (frame is None or _label(frame, 64)))
        _require(_uint(row["epoch"]))
        _require(attempt is None or (_uint(attempt) and attempt >= 1))
        _require(all(at is None or (_uint(at) and at <= row["t_ns"]) for at in (trigger, ack)))
        if trigger is not None and ack is not None:
            _require(ack >= trigger)
            self.ack_timings.append((ack - trigger) / _NS_PER_MS)
        self.imager_indexed += int(attempt is not None)
        self.imager_retries += int(attempt is not None and attempt > 1)
        self.imager_pending += int(reason == "pending")
        self.trigger_failures += int(reason not in {"pending", "acknowledged"})
        self.imager_reasons[_group(self.imager_reasons, reason)] += 1
        if frame is not None:
            self.frame_reasons[_group(self.frame_reasons, frame)] += 1

    def log(self, row):
        line = row["text"]
        _require(type(line) is str and _uint(row["epoch"]))
        self.fault_logs += int(bool(_MCU_FAULT.search(line)))
        self.stall_logs += int(bool(_MCU_STALL.search(line)))

    def fault(self, row):
        # Some sources can report a fault before opening a transport epoch.
        event = row.get("event")
        _require((row.get("epoch") is None or _uint(row["epoch"])) and (event is None or _label(event, 64)))
        if event:
            self.fault_reasons[_group(self.fault_reasons, event)] += 1
            # A recovery HELLO can restart numbering on the same serial reader.
            if event in {"reset_report", "mcu_unresponsive", "serial_connection_lost"}:
                self._end_intervals()

    def stall(self, row):
        duration = row["duration_ms"]
        _require(_number(duration) and duration >= 0)
        self.stalls.append(duration)

    def status_delay(self, row):
        age = row.get("main_thread_frame_age_ms")
        _require(age is None or (_number(age) and age >= 0))
        if age is not None:
            self.delayed_frame_ages.append(age)

    def stage(self, row):
        stage = row["stage"]
        _require(_label(stage, 64))
        self.stages[_group(self.stages, stage)] += 1
        self.last_stage = stage

    def report(self, *, keep_intervals):
        def intervals(values, reason):
            if not keep_intervals:
                return _distribution((), "recording_has_no_verified_loss_free_end")
            return _distribution(values, reason)

        status = dict(
            gaps_clock="host_status_callback_monotonic",
            gaps_ms=intervals(self.status_gaps, "no_same_epoch_status_intervals"),
            rx_to_main_thread_ms=_distribution(self.rx_latency, "no_reader_latency_observations"),
            stack_high_water_words=dict(count=self.stack_count, minimum=self.stack_min),
        )
        if not self.stack_count:
            status["stack_high_water_words"]["unavailable_reason"] = "no_positive_stack_high_water_samples"
        by_type = {}
        for name, (counts, timing) in self.command_groups.items():
            by_type[name] = dict(
                events=dict(counts),
                **{key: intervals(timing[key], "no_paired_command_events") for key in _TIMINGS},
            )
        commands = dict(by_type=by_type)
        if not by_type:
            commands["unavailable_reason"] = "no_command_events_recorded"
        pressure = {
            channel: dict(
                packet_absolute_error_counts=_distribution(self.raw_pressure_errors[channel], "no_paired_raw_pressure"),
                sample_absolute_error_psi=_distribution(self.psi_errors[channel], "no_paired_pressure_samples"),
                observed_return_to_band_ms=intervals(self.pressure_returns[channel], "no_return_to_same_target_band_observed"),
            )
            for channel, _, _ in _CHANNELS
        }
        used_credit_gaps = self.credit_gaps if keep_intervals else ()
        exposure = sum(used_credit_gaps)
        credits = dict(
            events=self.rows["credit"], stock_wells=len(self.credit_allocations) if self.rows["credit"] else None,
            droplets=self.droplets if self.rows["credit"] else None,
            credit_interval_ms=intervals(self.credit_gaps, "no_same_epoch_credit_intervals"),
            credit_events_per_minute=len(used_credit_gaps) * 60_000 / exposure if exposure else None,
        )
        if credits["credit_events_per_minute"] is None:
            credits["throughput_unavailable_reason"] = credits["credit_interval_ms"].get(
                "unavailable_reason", "nonpositive_observed_interval")
        if not self.rows["credit"]:
            credits["unavailable_reason"] = "no_credit_events_recorded"
        imaging = dict(
            attempts=self.rows["imager"],
            indexed_attempts=self.imager_indexed, retries=self.imager_retries if self.imager_indexed else None,
            resolved_trigger_attempts=self.rows["imager"] - self.imager_pending,
            trigger_failures=self.trigger_failures if self.rows["imager"] > self.imager_pending else None,
            pending=self.imager_pending if self.rows["imager"] else None,
            trigger_reasons=dict(self.imager_reasons), frame_reasons=dict(self.frame_reasons),
            trigger_to_ack_ms=_distribution(self.ack_timings, "no_trigger_and_ack_pair_in_same_attempt"),
        )
        if not self.rows["imager"]:
            imaging["unavailable_reason"] = "no_imager_attempts_recorded"
        if imaging["retries"] is None:
            imaging["retries_unavailable_reason"] = "no_indexed_imager_attempts"
        if imaging["trigger_failures"] is None:
            imaging["trigger_failures_unavailable_reason"] = "no_resolved_imager_triggers"
        observations = dict(
            stall_duration_ms=_distribution(self.stalls, "no_app_stall_events_recorded"),
            delayed_main_thread_frame_age_ms=_distribution(self.delayed_frame_ages, "no_frame_delay_age_observations"),
            fault_events=self.rows["fault"] or None,
            fault_events_by_kind=dict(self.fault_reasons),
            fault_or_watchdog_log_lines=self.fault_logs if self.rows["log"] else None,
            stall_log_lines=self.stall_logs if self.rows["log"] else None,
            stages=dict(self.stages), last_stage=self.last_stage,
        )
        if not self.rows["log"]:
            observations["log_unavailable_reason"] = "no_mcu_log_lines_recorded"
        if not self.rows["fault"]:
            observations["fault_events_unavailable_reason"] = "no_explicit_fault_events_recorded"
        if not self.rows["stage"]:
            observations["stages_unavailable_reason"] = "no_stage_markers_recorded"
        return dict(status=status, commands=commands, pressure=dict(
            **pressure, observed_return_band_counts=_PRESSURE_BAND_COUNTS,
            observed_return_band_scope="non_vacuum_targets_only",
            sustained_settling_unavailable_reason="first_in_band_sample_does_not_establish_sustained_settling",
        ), credits=credits, imaging=imaging, observations=observations)


def summarize(path, *, session=None, roundtrip=None):
    """Read a bounded JSONL trace. Coverage describes the recorder, not machine readiness.

    The acceptance timestamps and sequence belong to the host recorder. Epochs
    fence device counters and command lifecycles. When row loss is unlocalized,
    only individual observations are summarized, even in an intact prefix.
    """
    replay = _Replay()
    binding = _RecorderBinding()
    snapshots = None
    export = None
    path = Path(path)
    observed_session = dropped = array_diagnostics = None
    total = index = previous_at = 0
    problem = None
    digest = sha256()
    try:
        with path.open("rb") as source:
            while raw := source.readline(min(MAX_LINE_BYTES + 1, MAX_BYTES - total + 1)):
                total += len(raw)
                if total > MAX_BYTES:
                    problem = "recording_byte_limit"
                    digest = None
                    break
                digest.update(raw)
                if problem:
                    continue
                if index == MAX_ROWS or len(raw) > MAX_LINE_BYTES:
                    problem = "recording_row_limit"
                    continue
                if not raw.endswith(b"\n"):
                    problem = "truncated_row"
                    continue
                try:
                    row = json.loads(raw, object_pairs_hook=_unique, parse_float=_finite,
                                     parse_constant=_reject_constant)
                    _require(type(row) is dict and _label(row["kind"], 64))
                    _require(_uint(row["seq"]) and row["seq"] == index)
                    _require(_uint(row["t_ns"]) and row["t_ns"] >= previous_at)
                    kind = row["kind"]
                    if index == 0:
                        _require(kind == "start" and type(row["version"]) is int and row["version"] == 1
                                 and _label(row["session"]))
                        if session is not None and session != row["session"]:
                            problem = "session_mismatch"
                            continue
                        observed_session = row["session"]
                        if "array_diagnostics" in row:
                            array_diagnostics = row["array_diagnostics"]
                            _require(array_diagnostics in ("passive", "checkpoints"))
                    elif dropped is not None or kind == "start":
                        problem = "unexpected_session_boundary"
                        continue
                    elif kind == "end":
                        _require(_uint(row["dropped"]))
                        dropped = row["dropped"]
                    elif kind == "mcu_summary":
                        replay.rows[kind] += 1
                        export = row
                    elif kind in {"diagnostic_request", "diagnostic_ack", "diagnostic_line", "diagnostic_skipped"}:
                        if snapshots is None:
                            from .diagnostic_snapshots import SnapshotReplay
                            snapshots = SnapshotReplay()
                        replay.rows[kind] += 1
                        if (array_diagnostics == "checkpoints" and kind == "diagnostic_request"
                                and row.get("stage") != replay.last_stage):
                            snapshots.issues.add("checkpoint_stage_mismatch")
                        snapshots.observe(row, binding)
                    elif kind in {"hello", "hello_ack", "status_tail"}:
                        replay.rows[kind] += 1
                        binding.observe(row)
                    else:
                        replay.record(row)
                        binding.observe(row)
                    if export is not None and kind not in {"mcu_summary", "end"}:
                        binding.issues.add("activity_after_summary")
                    index += 1
                    previous_at = row["t_ns"]
                except (KeyError, RecursionError, ValueError):
                    problem = "invalid_row"
    except OSError:
        problem = "file_unavailable"
        digest = None

    issues = [problem] if problem else []
    if path.suffix.casefold() == ".partial":
        issues.append("unverified_close")
    if observed_session is None:
        coverage = "unavailable"
        if not issues:
            issues.append("no_recording")
    elif dropped is None or issues or dropped > 0:
        coverage = "partial"
        if dropped is None:
            issues.append("missing_end")
        elif dropped > 0:
            issues.append("recorder_dropped_rows")
    elif not replay.rows:
        coverage = "unavailable"
        issues.append("no_observations")
    else:
        coverage = "complete"
    report = dict(schema="telemetry-report-v1", session=observed_session, coverage=coverage, issues=issues,
                  sha256=digest.hexdigest() if digest is not None else None, rows=dict(replay.rows), dropped=dropped,
                  **replay.report(keep_intervals=coverage == "complete"))
    if array_diagnostics is not None:
        report["array_diagnostics"] = array_diagnostics
    if binding.hello_count or export is not None:
        report["recorder_binding"] = binding.report(coverage == "complete")
    if export is not None or roundtrip is not None:
        from .water96_diagnostics import correlate
        report["mcu"] = correlate(report, export, roundtrip)
    if snapshots is not None:
        boot = None
        if roundtrip is not None:
            from .water96_diagnostics import _witness, M56_IMAGE
            try:
                boot = _witness(report, M56_IMAGE, roundtrip)["mcu_boot_count"]
                if not _uint(boot, 0xffffffff) or not boot:
                    raise ValueError
            except (KeyError, ValueError, TypeError, AttributeError, IndexError):
                boot = None
                snapshots.issues.add("invalid_session_witness")
        if export is not None and snapshots.device != export.get("device"):
            snapshots.issues.add("debug_device_mismatch")
        report["diagnostics"] = snapshots.report(report, binding, boot)
    return report
