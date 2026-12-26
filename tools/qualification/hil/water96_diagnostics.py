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


def _source(host, export, receipt):
    """The app HELLO sequence alone repeats across boots. Use the owner's SAFE witness."""
    from tools.hil_pilot_contract import WATER96_ACTIONS

    if not receipt:
        raise ValueError("missing_roundtrip")
    if (receipt["action"] not in WATER96_ACTIONS or not host["session"]
            or receipt["transaction_id"] != host["session"]
            or receipt["windows_transaction_id"] != host["session"]):
        raise ValueError("session_mismatch")
    if "performance" in receipt and (not host["sha256"] or receipt["performance"]["sha256"] != host["sha256"]):
        raise ValueError("telemetry_digest_mismatch")
    trial = receipt[receipt["action"].replace("attended-", "operator_")]
    stage = receipt["stages"][0]
    safe = stage["safe_validation"]
    if (trial["role"] != receipt["action"].replace("attended-", "operator-")
            or stage["role"] != "candidate-1" or stage["status"] != "passed"
            or stage["artifact_sha256"] != IMAGE or stage["live_build_stamp"] != STAMP
            or safe["profile"] != "SAFE" or safe["status"] != "passed" or safe["result_count"] != 30
            or safe["run_id"] != trial["prior_run_id"] or stage["collector_evidence"]["run_id"] != trial["prior_run_id"]
            or type(trial["prior_run_id"]) is not int or not 0 < trial["prior_run_id"] < 2**32):
        raise ValueError("candidate_witness_mismatch")
    if (host["rows"].get("mcu_summary") != 1 or export["image"] != IMAGE
            or export["vid_pid"] != "10c4:ea60" or not re.fullmatch(r"/dev/ttyUSB[0-9]{1,3}", export["device"])
            or export["issue"] is not None or export["stopped"] is not True
            or not isinstance(export["text"], str) or not 0 < len(export["text"]) <= MAX_EXPORT):
        raise ValueError("incomplete_debug_capture")
    return trial


def _compare(host, trial, measured, issues):
    """Count gaps only inside trains. Starting a new train resets all three anchors."""
    binding = host["recorder_binding"]
    trains = binding["trains"]
    tracked = [t["pairs"] for t in trains if t["tracked"]]
    imaging = binding["imaging_pairs"]
    pairs = sum(t["pairs"] for t in trains) + imaging
    n = len(trains) + imaging
    expected = dict(phase=2 * pairs - n, pulseP=pairs - n, pulseR=pairs - n)
    intervals = measured["intervals"]
    if measured["sent"] != binding["status_chunks"]:
        issues.append("status_count_mismatch")
    if measured["starts"] != [pairs, pairs]:
        issues.append("start_count_mismatch")
    if any(intervals[key]["n"] != count for key, count in expected.items()):
        issues.append("interval_count_mismatch")
    if (measured["missing_tasks"] or not measured["critical_counts"]["arm"]
            or (host["imaging"]["attempts"] and not measured["retired_flash_tasks"])):
        issues.append("missing_task_measurements")
    if (any(intervals[key]["n"] < max(1, len(trains)) for key in ("dispatch", "ackwait"))
            or any(not intervals[key]["n"] for key in ("loopP", "loopR", "statusGap"))):
        issues.append("missing_timing_measurements")
    if trial["status"] != "passed":
        issues.append("interrupted_trial")
    result = trial.get("water96")
    if result is not None:
        if (not tracked or result["status"] != "passed" or result["session"] != binding["regulator_session"]
                or len(tracked) != result["credits"] or sum(tracked) != result["total_droplets"]
                or sorted(tracked) != sorted(result["droplets"].values())
                or binding["credits"] != result["droplets"] or host["credits"]["events"] != len(tracked)
                or host["credits"]["droplets"] != sum(tracked)
                or host["credits"]["stock_wells"] != len(tracked)):
            issues.append("credit_mismatch")
        # Production imaging also uses 20 Hz. Each single imaging pair
        # contributes one phase gap and no same-port gap.
        if result["frequency_hz"] == 20 and len(tracked) == len(trains):
            if any(intervals[k]["n"] and intervals[k]["min_us"] < limit
                   for k, limit in (("phase", 25000), ("pulseP", 50000), ("pulseR", 50000))):
                issues.append("compressed_spacing")
    elif tracked or binding["credits"] or trial["role"] in ("operator-array", "operator-print"):
        issues.append("missing_print_replay")
    return dict(trains=n, tracked_commands=len(tracked), tracked_pairs=sum(tracked),
                imaging_pairs=imaging, expected_starts_per_port=pairs, expected_intervals=expected)


def correlate(host, export, receipt):
    """Join only independently identified inputs. No print, readiness or release verdict."""
    from tools.pressure_performance_log import RejectedSamples
    from . import peaks, production_recorder, replay

    report = dict(schema="water96-mcu-v1", coverage="unavailable", issues=[], review=[],
                  physical_qualification=False)
    issues = report["issues"]
    if not export:
        issues.append("missing_export")
        return report
    try:
        trial = _source(host, export, receipt)
        binding = host["recorder_binding"]
        issues.extend(binding["issues"])
        if export["goodbye"] is not True:
            issues.append("unconfirmed_goodbye")
        if binding["hello_count"] != 1 or "unexpected_hello_ack" in issues or "missing_confirmed_hello" in issues:
            raise ValueError("ambiguous_hello")
        raw = export["text"].encode("ascii")
        try:
            measured = production_recorder.decode(raw, run=binding["hello_seq"], boot=trial["mcu_boot_count"])
        except RejectedSamples as exc:
            measured = dict(exc.summaries[0], boot=trial["mcu_boot_count"], sha256=exc.evidence["sha256"])
            issues.append("rejected_sensor_samples")
        report.update(image=IMAGE, device=export["device"], original_trial_status=trial["status"],
                      original_roundtrip_status=receipt["status"],
                      measured=measured, coverage="partial")
        report["comparison"] = _compare(host, trial, measured, issues)
        # High-water marks can span multiple sessions. Include the minimum
        # reported before imaging worker deletion even when no task is live.
        stack = measured["stack_words"].copy()
        if measured["retired_flash_tasks"]:
            stack["FlashMon"] = min(stack.get("FlashMon", 512), measured["flash_words"])
        report["review"] = peaks.screen_memory(dict(measured, stack_words=stack),
                                               allocations=peaks.STACK_WORDS | {"FlashMon": 512})
        # Select only the MCU limits. Host timestamps come from another clock.
        report["maxima_us"], warnings = replay.screen_timing(measured, {}, synthetic=True)
        report["review"].extend(warnings)
        if not issues:
            report["coverage"] = "complete"
    except (KeyError, IndexError, AttributeError, TypeError, ValueError, ArithmeticError) as exc:
        issues.append(str(exc)[:180] if type(exc) is ValueError else "invalid_recorder_evidence")
    return report
