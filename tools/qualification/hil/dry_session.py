"""Monitored dry regulator trials. No transport or device imports."""
from dataclasses import replace

from tools import hil_pilot_contract as contract
from .. import app_pressure_report as app
from ..app_mcu_report import STATUS_FIELDS, evidence_bytes
from . import attended, cases, dry, dry_checks, dry_exit, replay
from .batch import require
from .dry_cadence import STATUS_SLOT_NS, WorkingHoldCadence


def check_dry_regulators(run):
    require(run.perf.starts == (0, 0), "Unexpected dispense in D01/D02")
    require(run.stage("rehome").command_sequences == (4,) and run.stage("stop").command_sequences == (27, 28),
            "Missing dry boundary or shutdown")


class DryCase(cases.Case):
    profile = "D01+D02"

    def plan(self):
        return replace(self.recipe(self.profile), action=self.action)


class BoundDryTrial(attended.Trial):
    def identity(self):
        return dict(super().identity(), plan_sha256=dry.plan_digest(self.plan))

    def require_binding(self, binding):
        super().require_binding(binding)
        plan = binding["plan"]
        profile = self.profile
        require(plan.get("profile") == profile and plan["admitted"] is True
                and evidence_bytes(plan) == evidence_bytes(contract.app_plan(plan["candidate"], profile))
                and plan["items"][0]["hil"] == self.identity(), "Dry case requires the reviewed " + profile + " session")


class DryTrial(BoundDryTrial):
    profile = "d12"

    def confirm(self, events):
        # The queue verifier has no immediate controls. Verify them separately
        # below, and check RX continuity and recorder counts on the full stream.
        queue = [e for e in events if e["kind"] not in ("tx_PAUSE", "tx_RESUME")
                 and not (e["kind"] == "status" and e.get("Transport_paused") == 1)]
        checks = app._analyze_steps(queue, self.case.action, self.steps)
        windows, _ = replay.app_observations(self.plan, events, checks)
        require(len({e["generation"] for e in events if e["kind"] == "status"}) == 1
                and all(a["at_ns"] <= b["at_ns"] for a, b in zip(events, events[1:])),
                "Reader or clock changed")
        for e in events:
            if e["kind"] in ("tx_PAUSE", "tx_RESUME") or e.get("Transport_paused"):
                require(e["case"] == "rise-R", "Unexpected dry transport control")
            if e["kind"] == "status":
                require(not e.get("drop_total") and not e.get("drop_remain"), "Unexpected dispense")
        previous = None
        for stage, window, check in zip(self.plan.stages, windows, checks, strict=True):
            monitor = StageMonitor(stage, window.command_sequences[-1], previous)
            rows = events[window.first_event:window.last_event + 1]
            for row in rows:
                require(row["case"] == stage.expected.name, "Interleaved dry stages")
                monitor.observe(row, events[0]["session"])
            require(monitor.finished(), "Incomplete dry stage " + stage.expected.name)
            check["details"].update(monitor.measurements(rows))
            previous = monitor.endpoint()
        return checks


def trial():
    require(__debug__, "Disabled dry qualification checks")
    action = contract.APP_CASES["d12"]
    case = DryCase("dry-regulators", "head-free dry regulators", dry.plan, check_dry_regulators, action,
                   revision=3, check_revision=2)
    plan = case.plan()
    require(action == "attended-dry-regulators" and plan.fixture == case.fixture
            and dry.plan_digest(plan) == contract.APP_PLAN_SHA256["d12"]
            and len(plan.stages) == 26 and sum(s.expected.timeout for s in plan.stages) == 375
            and sum(len(s.expected.commands) for s in plan.stages) == 28,
            "Changed dry sequence or budget")
    return DryTrial(case, plan)


def check_dry_vacuum(run):
    require(run.perf.starts == (0, 0) and run.stage("restore").command_sequences == (8, 9)
            and run.stage("stop").command_sequences == (10, 11), "Wrong direct restore or unexpected dispense")


class VacuumCase(DryCase):
    profile = "D03"


def vacuum_status(name, row):
    if "cmd_depth" in row:
        # -2 psi is outside the unsigned telemetry scale. Stop on reported
        # refuel pressure at the v5 vacuum floor (-1.6 psi) or either +5 psi
        # limit. Print has no vacuum step and retains the ordinary low rail.
        require(1200 <= row["Pressure_P"] < 6007 and 240 < row["Pressure_R"] < 6007,
                "D03 reported pressure outside fixture bounds")
        require(row["drop_total"] == row["drop_remain"] == 0, "Unexpected dispense")
        if name in ("enable-both", "vacuum", "restore", "stop"):
            require(row["Refuel_width"] == 3000, "Lost saved refuel width")


class VacuumTrial(BoundDryTrial):
    profile = "d03"

    def confirm(self, events):
        checks = app._analyze_steps(events, self.case.action, self.steps)
        replay.app_observations(self.plan, events, checks)
        for row in events:
            if row["kind"] == "status":
                vacuum_status(row["case"], row)
        dry_exit.check_order([e for e in events if e["case"] == "restore"], 9)
        vacuum = next(stage for stage in self.plan.stages if stage.expected.name == "vacuum")
        dwell = dry_checks.measured_hold(vacuum, [e for e in events if e["case"] == "vacuum"], 7)
        next(c for c in checks if c["name"] == "vacuum")["details"]["dwell"] = dwell
        return checks


def vacuum_trial():
    action = contract.APP_CASES["d03"]
    case = VacuumCase("dry-vacuum", "rated dry vacuum fixture", dry.plan, check_dry_vacuum, action)
    plan = case.plan()
    require(__debug__ and action == "attended-dry-vacuum" and plan.fixture == case.fixture
            and dry.plan_digest(plan) == contract.APP_PLAN_SHA256["d03"]
            and len(plan.stages) == 6 and sum(s.expected.timeout for s in plan.stages) == 213
            and sum(len(s.expected.commands) for s in plan.stages) == 11
            and plan.stages[3].hold_s == 60 and not any(s.pause_correction for s in plan.stages),
            "Changed D03 sequence or budget")
    return VacuumTrial(case, plan)


def _retired(e, seq):
    return all(e[k] == seq for k in STATUS_FIELDS[1:5])


class StageMonitor:
    """Check each stage before advancing and recheck it from raw UART history."""

    def __init__(self, stage, seq, previous):
        self.previous = previous
        self.stage, self.seq = stage, seq
        self.step = stage.expected
        self.name = self.step.name
        self.begin = self.ready = self.ack = None
        self.phase = "seeking" if stage.pause_correction else "ordinary"
        self.positions, self.samples = [], []
        self.low = self.high = None
        self.pause_at = self.resume_at = None
        self.cadence = WorkingHoldCadence() if self.stage.hold_s else None

    def observe(self, e, session):
        kind, now = e["kind"], e["at_ns"]
        if kind == "tx" and self.begin is None:
            self.begin = now
        if kind == "accepted" and e["seq"] == self.seq:
            self.ack = now
        if kind in ("tx_PAUSE", "tx_RESUME"):
            require(e["seq"] == 0, "Wrong dry control sequence")
            self.check_control(kind[3:], now)
            if kind == "tx_PAUSE":
                self.pause_at, self.phase = now, "pausing"
            else:
                self.resume_at, self.phase = now, "resuming"
            self.samples.clear()
            self.positions.clear()
            return
        if kind != "status":
            return
        paused = e["Transport_paused"]
        if paused:
            require(paused == 1 and self.phase in ("pausing", "paused", "resuming"), "Unexpected Pause")
            if self.phase == "pausing":
                self.phase = "paused"
        elif self.phase == "resuming":
            self.phase = "resumed"
        else:
            require(self.phase != "paused", "Unrequested Resume")
        # Only the explicit Pause interval may assert this bit. All other
        # transport, fault, session and watermark checks still apply.
        app.check_status(dict(e, Transport_paused=0) if paused else e, session)
        pressure = "cmd_depth" in e
        if pressure:
            require(e["drop_total"] == e["drop_remain"] == 0, "Unexpected dispensing")
        if self.name in ("home", "reset-P", "reset-R", "rehome"):
            if pressure:
                require(all(abs(e[k] - app.AMBIENT) <= 44 for k in ("Pressure_P", "Pressure_R")),
                        "Unexpected pressure during D01")
            else:
                require(e["print_active"] == e["refuel_active"] == 0, "Regulation active during D01")
        if self.name.startswith("reset-") and not pressure:
            peer, expected = ("R", 250) if self.name == "reset-P" else ("P", 500)
            require(e[peer] == expected, "Peer moved during manual reset")
        if self.stage.operation == "set_pressure":
            axis = self.name[-1]
            if pressure:
                i = 1 if axis == "P" else 0
                peer, target = ("Pressure_R", "Tar_refuel") if i else ("Pressure_P", "Tar_print")
                require(e[target] == self.step.targets[i] and abs(e[peer] - self.step.targets[i]) <= 44,
                        "Steady peer outside pressure band")
            elif self.name == "working-P":
                require(e["R"] == 250, "Unrequested refuel motion")
        if self.ack is None:
            return
        if self.phase in ("seeking", "pausing", "paused", "resuming"):
            require(e["Last_completed"] == e["Last_retired"] == self.seq - 1,
                    "Refuel correction finished before confirmed Pause and Resume")
            if e["Current_command"] != self.seq or e["Last_accepted"] != self.seq:
                require(self.phase == "seeking" and not (self.samples or self.positions), "Lost paused correction")
                return
            if pressure:
                if self.phase == "seeking" and not self.samples and e["Tar_refuel"] != 3386:
                    return
                require(e["Tar_refuel"] == 3386 and e["Tar_print"] == app.PRINT
                        and e["Pressure_R"] < 3386 - 44 and e["cmd_depth"] == 0, "Missed refuel correction")
            elif self.phase == "paused" and (e["print_active"] or e["refuel_active"]):
                require(not self.positions, "Drive restarted while paused")
                self.samples.clear()
                return
            if self.phase in ("pausing", "resuming"):
                return
        elif self.ready is None and not _retired(e, self.seq):
            return
        bucket = self.samples if pressure else self.positions
        if self.cadence is not None:
            require(_retired(e, self.seq), "Interrupted pressure hold")
            self.cadence.observe(e)
        bucket.append(e)
        if self.phase in ("seeking", "paused"):
            return
        if pressure:
            value = (e["Pressure_P"], e["Pressure_R"])
            self.low = list(value) if self.low is None else list(map(min, self.low, value))
            self.high = list(value) if self.high is None else list(map(max, self.high, value))
        if self.stage.hold_s:
            steady = app.settled(self.step, self.samples[-3:] + self.positions[-3:], self.seq, None)
            if self.ready is not None:
                require(steady, "Lost regulation during working hold")
            elif steady:
                require(now - self.begin <= 12_000_000_000, "Working pressures settled too late")
                self.ready = now

    def check_control(self, name, now):
        require(name == self.control_due() and all(0 <= now - rows[-1]["at_ns"] <= STATUS_SLOT_NS
                                                  for rows in (self.positions, self.samples)),
                "Unverified or late dry control")

    def control_due(self):
        if not self.positions or not self.samples:
            return None
        p, s = self.positions, self.samples
        if (self.phase == "seeking" and p[-1]["R"] > p[0]["R"]
                and s[-1]["Pressure_R"] >= max(app.REFUEL, s[0]["Pressure_R"]) + 5):
            require(p[-1]["refuel_active"] == p[-1]["print_active"] == 1, "Expected both regulators active")
            return "PAUSE"
        if self.phase == "paused" and min(len(p), len(s)) >= 3:
            require(len({(e["P"], e["R"]) for e in p}) == 1, "Paused drives not stationary")
            return "RESUME"
        return None

    def finished(self):
        if self.phase not in ("ordinary", "resumed") or min(len(self.samples), len(self.positions)) < 3:
            return False
        if not app.settled(self.step, self.samples[-6:] + self.positions[-6:], self.seq, None):
            return False
        if self.stage.operation == "set_pressure":
            axis = self.name[-1]
            index = "PR".index(axis)
            entry, sample = self.previous
            delta = self.step.targets[index] - sample["Tar_print" if axis == "P" else "Tar_refuel"]
            travel = self.positions[-1][axis] - entry[axis]
            require(abs(delta) < 16 or travel * delta > 0, "Stationary or wrong-way pressure correction")
        if self.stage.hold_s:
            return self.ready is not None and self._held() >= self.stage.hold_s * 10**9
        endpoint = {"home": (250, 250), "reset-P": (500, 250), "reset-R": (500, 500), "rehome": (250, 250)}
        if self.name in endpoint:
            return (all((e["P"], e["R"]) == endpoint[self.name] for e in self.positions[-3:])
                    and all(abs(e[k] - app.AMBIENT) <= 44 for e in self.samples[-3:]
                            for k in ("Pressure_P", "Pressure_R")))
        return True

    def endpoint(self):
        return self.positions[-1], self.samples[-1]

    def _held(self):
        return min(self.positions[-1]["at_ns"], self.samples[-1]["at_ns"]) - self.ready

    def measurements(self, rows):
        """UART observations only. Keep transition samples separate from retired values."""
        result = dict(endpoint=[self.positions[-1][k] for k in "PR"], targets=list(self.step.targets),
                      retired_pressure_min=self.low, retired_pressure_max=self.high, phase=self.phase)
        if self.previous:
            entry, sample = self.previous
            result["net_steps"] = [self.positions[-1][k] - entry[k] for k in "PR"]
            result["travel_steps"] = []
            for port in "PR":
                path = [entry[port]] + [row[port] for row in rows if port in row]
                result["travel_steps"].append(sum(abs(b - a) for a, b in zip(path, path[1:])))
        if self.stage.operation == "set_pressure":
            axis = self.name[-1]
            key = "Pressure_" + axis
            target = self.step.targets["PR".index(axis)]
            direction = 1 if target > sample[key] else -1
            pressure = [row for row in rows if key in row]
            lag = next(((row["at_ns"] - self.begin) // 1000 for row in pressure
                        if (row[key] - sample[key]) * direction >= 5), None)
            overshoot = max(0, max((row[key] - target) * direction for row in pressure))
            # Find the first confirmed plateau using only post-retirement
            # chunks. A Pause or transit time remains part of this duration.
            chunks = ([], [])
            for row in sorted(self.positions + self.samples, key=lambda e: e["at_ns"]):
                chunks[int(key in row)].append(row)
                if app.settled(self.step, chunks[0][-3:] + chunks[1][-3:], self.seq, None):
                    result["settled_us"] = (row["at_ns"] - self.begin) // 1000
                    break
            result.update(axis=axis, initial_error=target - sample[key], lag_five_counts_us=lag,
                          overshoot_counts=overshoot, final_error=target - pressure[-1][key])
        if self.stage.hold_s:
            result["hold_ms"] = self._held() // 10**6
            result["max_stream_gap_ns"] = dict(self.cadence.max_gap_ns)
            held = [e for e in self.samples if e["at_ns"] >= self.ready]
            result["hold_span_counts"] = [max(e[k] for e in held) - min(e[k] for e in held)
                                          for k in ("Pressure_P", "Pressure_R")]
        if self.stage.pause_correction:
            result["pause_ms"] = (self.resume_at - self.pause_at) // 10**6
        return result
