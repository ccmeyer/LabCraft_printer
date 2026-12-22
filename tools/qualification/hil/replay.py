"""Offline observations and mandatory checks. No Qt, serial or machine imports."""

from dataclasses import asdict, dataclass
import traceback

from .. import app_pressure_report as reference
from ..app_mcu_report import STATUS_FIELDS

ANALYZER = "hil-4.1"


@dataclass(frozen=True)
class Window:
    name: str
    operation: str
    ordinal: int
    command_sequences: tuple[int, ...]
    first_event: int  # zero-based inclusive indices in the unmodified event list
    last_event: int
    elapsed_ms: int
    print_steps: tuple
    refuel_steps: tuple
    progress: tuple


@dataclass(frozen=True)
class Interval:
    count: int
    min_us: int | None
    mean_us: int | None
    max_us: int | None


@dataclass(frozen=True)
class Performance:
    starts: tuple
    adjacent: Interval
    print_gaps: Interval
    refuel_gaps: Interval


@dataclass(frozen=True)
class Run:
    session: int
    generation: str
    windows: tuple[Window, ...]
    perf: Performance

    def stage(self, name):
        (one,) = (w for w in self.windows if w.name == name)
        return one

    def stages(self, operation):
        return tuple(w for w in self.windows if w.operation == operation)


def _counter(value):
    return type(value) is int and 0 <= value <= 0xffffffff


def _continuity(events):
    """The legacy recorder includes queue ACKs in rx but stores only their seq."""
    rx = 0
    sent = {}
    last_status = None
    max_ack_ns = max_gap_ns = 0
    previous = (0,) * 4
    for i, row in enumerate(events):
        kind, name, at = row["kind"], row["case"], row["at_ns"]
        where = f"{name} event {i}"
        if type(at) is not int or at < 0:
            raise ValueError(f"{where} invalid timestamp")
        if kind != "status" and not _counter(row["seq"]):
            raise ValueError(f"{where} invalid command sequence")
        if kind == "tx":
            sent[row["seq"]] = at
            if not all(type(v) is int for v in row["command"][1:]):
                raise ValueError(f"{where} noninteger command parameter")
        if kind.startswith("tx"):
            continue
        rx += 1
        if kind == "accepted":
            if row["seq"] not in sent:
                raise ValueError(f"{where} ACK before command")
            max_ack_ns = max(max_ack_ns, at - sent[row["seq"]])
            continue
        if not _counter(row["rx"]) or row["rx"] != rx:
            raise ValueError(f"{where} expected receive index {rx}, got {row['rx']}")
        if kind != "status":
            continue
        if not isinstance(row["generation"], str) or not row["generation"]:
            raise ValueError(f"{where} missing reader generation")
        counters = tuple(row[k] for k in STATUS_FIELDS[1:5])
        if any(not _counter(v) or v < old or v > len(sent) for v, old in zip(counters, previous)):
            raise ValueError(f"{where} stale or unissued status sequence")
        previous = counters
        if ("P" in row) == ("cmd_depth" in row):
            raise ValueError(f"{where} expected one status half")
        fields = (("P", "R", "print_active", "refuel_active") if "P" in row else
                  ("Pressure_P", "Pressure_R", "Tar_print", "Tar_refuel", "Print_width",
                   "Refuel_width", "Disp_freq", "drop_total", "drop_remain"))
        if any(type(row.get(k)) is not int for k in fields):
            raise ValueError(f"{where} incomplete status half")
        if last_status is not None:
            max_gap_ns = max(max_gap_ns, at - last_status)
            if at - last_status > 2_500_000_000:
                raise ValueError(f"{where} status stream stalled")
        last_status = at
    for name, limit in (("initial", 8), ("close", 7)):
        times = [e["at_ns"] for e in events if e["case"] == name]
        if times[-1] - times[0] > limit * 10**9:
            raise ValueError(f"{name} deadline exceeded")
    return {"host_ack": max_ack_ns / 1000, "host_status_gap": max_gap_ns / 1000}


def progress_sample(row, sequence, requested, *, started, index):
    """Allow an idle frame in flight before the first active observation."""
    done, left = row["drop_total"], row["drop_remain"]
    if not (_counter(done) and _counter(left)):
        raise ValueError(f"dispense event {index} incomplete counts")
    if not started and (done, left) == (0, 0) and row["Current_command"] < sequence:
        return None
    if done + left != requested:
        raise ValueError(f"dispense event {index} reported {done}/{left}, expected sum {requested}")
    return done, left


def _window(ordinal, stage, check, events):
    step = stage.expected
    rows = [(i, e) for i, e in enumerate(events) if e["case"] == step.name]
    positions = [e for _, e in rows if "P" in e]
    progress = []
    if stage.operation == "dispense":
        requested = step.commands[0][1]
        for i, row in rows:
            if "drop_total" not in row:
                continue
            pair = progress_sample(row, check["details"]["last_completed"], requested,
                                   started=bool(progress), index=i)
            if pair is not None:
                progress.append(pair)
    commands = tuple(e["seq"] for _, e in rows if e["kind"] == "tx")
    return Window(step.name, stage.operation, ordinal, commands, rows[0][0], rows[-1][0],
                  check["details"]["elapsed_ms"],
                  tuple(e["P"] for e in positions), tuple(e["R"] for e in positions), tuple(progress))


def app_observations(plan, events, checks):
    peaks = _continuity(events)
    if not _counter(events[0]["session"]):
        raise ValueError("Invalid regulator session")
    windows = tuple(_window(i, s, c, events)
                    for i, (s, c) in enumerate(zip(plan.stages, checks, strict=True), 1))
    return windows, peaks


def observations(plan, events, checks, session, *, synthetic):
    """Called only with the independent command replay and verified recorder session."""
    windows, peaks = app_observations(plan, events, checks)
    if session["run_id"] != events[0]["seq"] or session["generation"] != 2:
        raise ValueError("Wrong workload session")
    gaps = session["intervals"]

    def gap(key):
        g = gaps[key]
        if not g["n"]:
            return Interval(0, None, None, None)
        return Interval(g["n"], g["min_us"], g["mean_us"], g["max_us"])

    perf = Performance(tuple(session["starts"]), gap("phase"), gap("pulseP"), gap("pulseR"))
    generation = next(e["generation"] for e in events if e["kind"] == "status")
    run = Run(events[0]["session"], generation, windows, perf)
    peaks, review = screen_timing(session, peaks, synthetic=synthetic)
    if plan.action == reference.SUSTAINED and perf.adjacent.mean_us * 95 > 30852 * 100:
        review.append(f"Alternating mean {perf.adjacent.mean_us} us exceeds 5% rate loss threshold")
    return run, peaks, review


def screen_timing(session, peaks, *, synthetic):
    """Apply the common app timing budgets separately from workload-specific rate checks."""
    gaps = session["intervals"]
    # Screening only, separate from the mandatory minima and counts enforced
    # by pressure_performance_log.verify. No tuning of runtime limits here.
    limits = dict(phase=75000, pulseP=110000, pulseR=110000, freshP=15000, freshR=15000,
                  loopP=6000, loopR=6000, dispatch=2000, ackwait=50000, statusTx=25000,
                  statusGap=85000)
    if session.get("recorder_version") in (2, 3, 4, 5):
        peaks.update(update=session["update_max_us"], critical=max(session["critical_max_us"].values()),
                     stack_scan=session["scan_us"])
        limits.update(update=5, critical=25, stack_scan=5000)
    # Windows scheduling against an in-memory peer is not Pi/UART latency.
    if not synthetic:
        limits.update(host_status_gap=85000, host_ack=10000)
    peaks.update({key: value["max_us"] for key, value in gaps.items() if value["n"]})
    review = [f"{key} peak {peaks[key]} us exceeds {limit} us" for key, limit in limits.items()
              if key in peaks and peaks[key] > limit]
    return peaks, review


def assess(case, plan, events, checks, measured, *, synthetic, drain_s=None, legacy_fixture=False):
    """Apply the same independent check during offline replay and after restoration."""
    if not __debug__:
        raise ValueError("Python assertions disabled")
    campaign = measured["sessions"]
    if len(campaign) != 3:
        raise ValueError("Missing associated recorder sessions")
    session = campaign[1]
    run, peaks, review = observations(plan, events, checks, session, synthetic=synthetic)
    report = dict(analyzer=ANALYZER, status="failed", observed=asdict(run), peaks_us=peaks,
                  review=review, check=case.check.__name__)
    if session.get("recorder_version") in (2, 3, 4, 5):
        from .peaks import recorder_costs, screen_campaign
        # The original --peaks fixture predates correlated UART totals.
        if not (legacy_fixture and synthetic and session["recorder_version"] in (2, 3)):
            # Comm sends pressure/queue in chunk 0 and positions in chunk 1.
            received = [sum(e["kind"] == "status" and field in e for e in events) for field in ("cmd_depth", "P")]
            if received != session["sent"]:
                raise ValueError("App and recorder status totals differ")
            review.extend(screen_campaign(campaign, app=True)["review"])
        if session["recorder_version"] in (4, 5):
            report["recorder"] = recorder_costs(measured, measured["capture_bytes"], drain_s)
        report.update(analyzer="hil-6d.1" if synthetic else "hil-6e.1", peak_windows=session["peak_windows"],
                      critical_max_us=session["critical_max_us"])
    try:
        outcome = case.check(run)
        if outcome is not None:
            raise ValueError("Checks must assert and return None")
    except Exception as exc:
        frame = traceback.extract_tb(exc.__traceback__)[-1]
        report["error"] = f"{report['check']} line {frame.lineno} {frame.line} {exc}".strip()
        return report
    report["status"] = "review" if review else "passed"
    return report
