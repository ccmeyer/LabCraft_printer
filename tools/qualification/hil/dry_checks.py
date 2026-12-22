"""Dry replay and monitored vacuum dwell. No Qt, device or operator authority."""

from .. import app_pressure_report as app
from ..app_mcu_report import STATUS_FIELDS, evidence_bytes
from . import dry, dry_exit
from .batch import require
from .dry_cadence import STATUS_SLOT_NS, WorkingHoldCadence
from .replay import app_observations


def _chunks(rows):
    return ([e for e in rows if "cmd_depth" in e], [e for e in rows if "P" in e])


def initial(events):
    frames = [e for e in events if e["kind"] == "status"]
    for row in frames:
        app.check_status(row, events[0]["session"])
    require(app.settled(app.Step("initial", (), False, dry.AMBIENT), frames, 0, None),
            "Initial dry fixture is not ambient and idle")


def before_control(rows, name, seq, session):
    paused = name == "RESUME"
    if paused:
        boundary = next(i for i, e in enumerate(rows) if e["kind"] == "tx_PAUSE")
        before = _chunks(rows[:boundary])[1][-1]
        rows = rows[boundary + 1:]
        require(all(e["kind"] == "status" for e in rows), "Command during pause")
    else:
        require([e["seq"] for e in rows if e["kind"] == "accepted"] == [seq], "Correction not acknowledged")
    pressure, position = _chunks(rows)
    require(min(len(pressure), len(position)) >= 3
            and all(e["Tar_refuel"] == 3386 and app.REFUEL < e["Pressure_R"] < 3386 - 44
                    for e in pressure), "Expected an unfinished refuel correction before " + name)
    for e in pressure + position:
        require(e["Transport_paused"] == int(paused) and e["Current_command"] == e["Last_accepted"] == seq
                and e["Last_completed"] == e["Last_retired"] == seq - 1,
                "Missing pause state or target no longer pending")
        # The generic app check requires running transport. Check that one bit
        # above and all other health fields here without modifying the trace.
        app.check_status(dict(e, Transport_paused=0), session)
    require(all(e["print_active"] == e["refuel_active"] == int(not paused) for e in position),
            "Regulators did not follow pause")
    require(all(e["Tar_print"] == app.PRINT and abs(e["Pressure_P"] - app.PRINT) <= 44
                and e["drop_total"] == e["drop_remain"] == e["cmd_depth"] == 0
                for e in pressure), "Peer drift or unexpected work during correction")
    if paused:
        require(all((e["P"], e["R"]) == (before["P"], before["R"]) for e in position),
                "Paused position changed")
    else:
        require(position[-1]["R"] > position[0]["R"] and pressure[-1]["Pressure_R"] > pressure[0]["Pressure_R"],
                "No refuel correction in progress")


def _controls(rows, seq, session):
    controls = [(i, e) for i, e in enumerate(rows) if e["kind"] in ("tx_PAUSE", "tx_RESUME")]
    require([(e["kind"], e["seq"]) for i, e in controls] == [("tx_PAUSE", 0), ("tx_RESUME", 0)],
            "Missing or reordered correction controls")
    for index, event in controls:
        before_control(rows[:index], event["kind"][3:], seq, session)
    return rows[controls[-1][0] + 1:]


def settled(stage, rows, seq):
    frames = [e for e in rows if e["kind"] == "status"]
    app.check_window(stage.expected, frames)
    require(app.settled(stage.expected, frames, seq, None), "Unsettled " + stage.expected.name)


def _hold_sample(step, row, seq):
    require(all(row[k] == seq for k in STATUS_FIELDS[1:5]), "Stale dwell sequence")
    if "cmd_depth" in row:
        require(app.empty(row) and (row["Tar_print"], row["Tar_refuel"]) == step.targets
                and abs(row["Pressure_P"] - step.targets[0]) <= 44
                and abs(row["Pressure_R"] - step.targets[1]) <= (120 if step.name == "vacuum" else 44),
                "Pressure outside hold band")
    else:
        require(row["print_active"] == row["refuel_active"] == 1, "Regulation interrupted during hold")


def hold_samples(step, frames, seq, *, stationary=True):
    pressure, position = _chunks(frames)
    require(min(len(pressure), len(position)) >= 3, "Insufficient dwell samples")
    # The synthetic peer settles immediately after the last ACK/resume.
    # No sliding restart after a bad sample, no credit for pre-settlement time.
    working = step.name == "working-R"
    if working:
        cadence = WorkingHoldCadence()
        for row in frames:
            if row["kind"] == "status":
                cadence.observe(row)
    for chunk in (pressure, position):
        for row in chunk:
            _hold_sample(step, row, seq)
        if not working:
            require(all(0 < b["at_ns"] - a["at_ns"] <= STATUS_SLOT_NS for a, b in zip(chunk, chunk[1:])),
                    "Dwell sample gap")
    if stationary:
        require(len({(e["P"], e["R"]) for e in position}) == 1, "Unexpected travel during synthetic hold")
    return pressure, position


def _hold(stage, rows, seq):
    step = stage.expected
    start = max(i for i, e in enumerate(rows) if e["kind"] in ("accepted", "tx_RESUME"))
    pressure, position = hold_samples(step, rows[start + 1:], seq)
    return _hold_summary(stage, rows, pressure, position)


class VacuumHold:
    """Same single, non-restarting dwell on the worker and in measured replay."""

    def __init__(self, stage, seq):
        from collections import deque
        self.stage, self.seq = stage, seq
        self.begin = self.ack = self.ready = None
        self.recent = (deque(maxlen=3), deque(maxlen=3))
        self.cadence = WorkingHoldCadence()
        self.pressure, self.position = [], []

    def observe(self, row):
        now = row["at_ns"]
        if row["kind"] == "tx":
            require(row["seq"] == self.seq and self.begin is None, "Wrong vacuum entry")
            self.begin = now
        elif row["kind"] == "accepted":
            require(row["seq"] == self.seq and self.begin is not None and self.ack is None,
                    "Unexpected vacuum acknowledgment")
            self.ack = now
        elif row["kind"] == "status" and self.ack is not None and now > self.ack:
            if self.ready is not None:
                self._sample(row)
                return
            self.recent[int("P" in row)].append(row)
            if min(map(len, self.recent)) < 3:
                return
            samples = sorted((*self.recent[0], *self.recent[1]), key=lambda e: e["at_ns"])
            if app.settled(self.stage.expected, samples, self.seq, None):
                require(now - self.begin <= (self.stage.expected.timeout - self.stage.hold_s) * 10**9,
                        "Late settling before dwell")
                self.ready = now
                for sample in samples:
                    self._sample(sample)

    def _sample(self, row):
        self.cadence.observe(row)
        _hold_sample(self.stage.expected, row, self.seq)
        (self.pressure if "cmd_depth" in row else self.position).append(row)

    def finished(self):
        return (self.ready is not None and min(self.cadence.last.values()) - self.ready >= self.stage.hold_s * 10**9)


def measured_hold(stage, rows, seq):
    hold = VacuumHold(stage, seq)
    for row in rows:
        hold.observe(row)
    require(hold.ready is not None, "No confirmed vacuum plateau")
    return _hold_summary(stage, rows, hold.pressure, hold.position)


def _hold_summary(stage, rows, pressure, position):
    step = stage.expected
    ready = max(pressure[2]["at_ns"], position[2]["at_ns"])
    end = min(pressure[-1]["at_ns"], position[-1]["at_ns"])
    require(ready - rows[0]["at_ns"] <= (step.timeout - stage.hold_s) * 10**9,
            "Late settling before dwell")
    require(end - ready >= stage.hold_s * 10**9, "Short dwell after settling")
    return dict(hold_ms=(end - ready) // 10**6, samples=len(pressure),
                pressure_range={key: [min(e[key] for e in pressure), max(e[key] for e in pressure)]
                                for key in ("Pressure_P", "Pressure_R")})


def stage_result(stage, rows, seq, previous, session, exit_record=None):
    step = stage.expected
    require(rows and rows[-1]["at_ns"] - rows[0]["at_ns"] <= step.timeout * 10**9,
            "Dry stage deadline exceeded " + step.name)
    running = _controls(rows, seq, session) if stage.pause_correction else rows
    pressure, position = _chunks(rows)
    numbers = list(range(seq - len(step.commands) + 1, seq + 1))
    require([e["seq"] for e in rows if e["kind"] == "accepted"] == numbers, "Missing dry acknowledgment")
    for row in running:
        if row["kind"] == "status":
            app.check_status(row, session)
    require(all(e["drop_total"] == e["drop_remain"] == 0 for e in pressure), "Unexpected dispense")
    settled(stage, running, seq)
    result = dict(stage=step.name, retired=seq, end_steps=[position[-1][k] for k in "PR"])
    if stage.operation == "home_regulators" or step.name.startswith("reset-"):
        expected = {"reset-P": (500, 250), "reset-R": (500, 500)}.get(step.name, (250, 250))
        require(all(e["print_active"] == e["refuel_active"] == 0 for e in position)
                and all((e["P"], e["R"]) == expected for e in position[-3:])
                and all(abs(e[k] - app.AMBIENT) <= 44 for e in pressure for k in ("Pressure_P", "Pressure_R")),
                "Wrong home/reset endpoint or pressure")
        if step.name.startswith("reset-"):
            axis = step.name[-1]
            peer = "R" if axis == "P" else "P"
            entry = _chunks(previous)[1][-1]
            require(entry[axis] == 250 and all(e[peer] == entry[peer] for e in position),
                    "Stationary reset or peer drift")
    if stage.operation == "set_pressure":
        axis = step.name[-1]
        peer = "R" if axis == "P" else "P"
        prior, pos = _chunks(previous)
        key = "Tar_print" if axis == "P" else "Tar_refuel"
        delta = pressure[-1][key] - prior[-1][key]
        progress = (position[-1][axis] - pos[-1][axis]) * delta
        require(progress > 0 or (abs(delta) < 16 and progress == 0), "Stationary or wrong-way correction")
        result["targets"] = list(step.targets)
        require(all(e[peer] == pos[-1][peer] for e in position), "Peer position changed")
    if step.name in ("enable-both", "vacuum", "restore", "stop") and step.targets != dry.AMBIENT:
        require(all(e["Refuel_width"] == 3000 for e in pressure), "Lost saved refuel width")
    if step.name == "restore":
        result["exit"] = dry_exit.verify(rows, seq, session, exit_record)
    if stage.hold_s or stage.operation == "set_pressure":
        result.update(_hold(stage, rows, seq))
    return result


def analyze(recipe, events, exit_record=None):
    # The standard replay accepts only queue traffic. Retain every frame for
    # continuity, then verify the immediate controls in the full stage below.
    require(isinstance(events, list) and events, "Missing synthetic events")
    require((recipe.name == "D03") == (exit_record is not None), "Wrong EXIT evidence scope")
    queue = []
    paused = False
    for e in events:
        if e["kind"] == "status":
            require(not e.get("drop_total") and not e.get("drop_remain"), "Unexpected dispense")
        if e["kind"] in ("tx_PAUSE", "tx_RESUME"):
            require(e["case"] == "rise-R", "Unplanned pause or resume")
            paused = e["kind"] == "tx_PAUSE"
        elif paused:
            require(e["case"] == "rise-R" and e["kind"] == "status"
                    and e["Regulator_motion"]["session"] == events[0]["session"], "Invalid pause interval")
        else:
            queue.append(e)
    checks = app._analyze_steps(queue, None, tuple(s.expected for s in recipe.stages))
    windows, _ = app_observations(recipe, events, checks)
    require(len({e["generation"] for e in events if e["kind"] == "status"}) == 1,
            "Reader generation changed")
    require(all(a["at_ns"] < b["at_ns"] for a, b in zip(events, events[1:])), "Invalid virtual clock")
    initial([e for e in events if e["case"] == "initial"])
    previous = None
    results = []
    for stage, window in zip(recipe.stages, windows, strict=True):
        rows = events[window.first_event:window.last_event + 1]
        results.append(stage_result(stage, rows, window.command_sequences[-1], previous,
                                    events[0]["session"], exit_record))
        previous = rows
    return results


def replay(profile, folder):
    report = dict(profile=profile, source=dry.SOURCE, authority="offline only",
                  check_revision=4 if profile == "D03" else 3 if profile in ("D02", "D01+D02") else 2,
                  inputs={}, status="failed", physical_qualification=False)
    try:
        recipe = dry.plan(profile)
        from .evidence import _load
        saved = _load(folder / "dry.json", report)
        events = saved.pop("events")
        exit_record = None
        if profile == "D03":
            require("exit" in saved, "D03 needs new EXIT evidence. Rehearse revision 2 offline.")
            exit_record = saved.pop("exit")
        require(evidence_bytes(saved) == evidence_bytes(dry.identity(profile)), "Wrong dry simulation identity")
        report.update(stages=analyze(recipe, events, exit_record), plan_sha256=saved["plan_sha256"],
                      command_replay="passed", status="passed")
        if profile == "D03":
            report.update(status="review", simulated_exit="passed", review=[dry.DIRECT_EXIT_REVIEW])
    except (ValueError, TypeError, KeyError, IndexError, AttributeError, OSError, StopIteration) as exc:
        report["error"] = f"{type(exc).__name__} {exc}"
    return report
