"""Offline D04 connection and retirement checks. No serial open or live grant."""

from collections import deque
from time import monotonic_ns

from .. import app_pressure_report as app
from . import array_replay, array_resources, d04, d04_replay
from .array_fixture import WATER_COUNTS
from .batch import require

AMBIENT = (app.AMBIENT,) * 2
START = (
    app.Step("initial", (), False, AMBIENT),
    app.Step("motors", (("ENABLE_MOTORS", 0, 0, 0),), False, AMBIENT),
    app.Step("home", tuple((op, 10000, 1000, 1000) for op in ("HOME_Z", "HOME_XY", "HOME_PR_BOTH")),
             False, AMBIENT, 90),
    app.Step("preset", (("ABSOLUTE_PRESSURE_P", 2162, 0, 0),
                        ("ABSOLUTE_PRESSURE_R", 1900, 0, 0)), False, WATER_COUNTS),
    app.Step("enable", app.ON, True, WATER_COUNTS),
    app.Step("widths", (("SET_WIDTH_P", 1300, 0, 0), ("SET_WIDTH_R", 3000, 0, 0)), True, WATER_COUNTS),
)
END = (
    app.Step("ambient-P", (("ABSOLUTE_PRESSURE_P", app.AMBIENT, 0, 0),), True, (app.AMBIENT, 1900)),
    app.Step("ambient-R", (("ABSOLUTE_PRESSURE_R", app.AMBIENT, 0, 0),), True, AMBIENT),
    app.Step("stop", app.OFF, False, AMBIENT),
    app.Step("disable", (("DISABLE_MOTORS", 0, 0, 0), ("GRIPPER_OFF", 0, 0, 0)), False, AMBIENT),
)
COUNTERS = ("Current_command", "Last_completed", "Last_accepted", "Last_retired")


def check_hello(frame, session, hello):
    import Machine_FreeRTOS as mcu

    require(type(session) is int and 0 < session < 2**32 and type(hello) is int and 0 < hello < 2**32 - 1
            and frame == mcu.build_frame(mcu.HELLO, hello, p1=mcu.REGULATOR_HELLO_V1, p2=session, p3=0),
            "Wrong fresh HELLO")


def check_control(row, code, seq):
    import Machine_FreeRTOS as mcu

    require((row["ack_cmd"], row["seq32"], row["seq8"]) == (code, seq, seq % 256), "Wrong control reply")
    if code == mcu.HELLO_ACK:
        needed = mcu.REQUIRED_TRANSPORT_CAPS | mcu.TRANSPORT_CAP_REGULATOR_MOTION | mcu.TRANSPORT_CAP_DISPENSE_RESULT
        require((row.get("capabilities") or 0) & needed == needed, "Missing D04 transport capabilities")


def issue(controller, name):
    """Application requests shared by the scripted peer and the status-driven runner."""
    if name in ("motors", "disable"):
        controller.toggle_motors()
    elif name == "home":
        require(controller.home_machine(), "Home refused")
    elif name == "preset":
        require(controller.set_absolute_print_pressure(0.6) and controller.set_absolute_refuel_pressure(0.3),
                "Water target refused")
    elif name in ("enable", "stop"):
        require(controller.toggle_regulation(), "Regulation refused")
    elif name == "widths":
        require(controller.set_print_pulse_width(1300) and controller.set_refuel_pulse_width(3000),
                "Water timing refused")
    elif name == "ambient-P":
        require(controller.set_absolute_print_pressure(0.0), "Ambient print target refused")
    elif name == "ambient-R":
        require(controller.set_absolute_refuel_pressure(0.0), "Ambient refuel target refused")
    else:
        raise ValueError("Unplanned step")


def run_offline(peer, wait):
    """One synthetic connection. Any interruption exits without issuing a compensating sequence."""
    for step in START:
        peer.step(step.name)
    peer.capture.water()
    peer.workload(wait)
    peer.capture.shutdown(clear=peer.clearance())
    for step in END:
        peer.step(step.name)
    peer.disconnect()


class StageMonitor:
    """Verify one side of the rack workflow before dispatch and again from raw bytes."""

    def __init__(self, session, begin, *, returned=None, frontier=0):
        self.session, self.at, self.returned = session, begin, returned
        self.steps = deque(START if returned is None else END)
        self.seq = self.first = frontier
        self.commands = deque(self.steps[0].commands)
        self.pending = deque()
        self.sent = [0, 0]
        self.rows = []
        self.last = {}

    def check_time(self, at):
        require(self.steps and 0 <= at - self.at <= self.steps[0].timeout * 10**9, "D04 stage deadline")

    def write(self, frame, at):
        import Machine_FreeRTOS as mcu

        self.check_time(at)
        require(self.commands, "Unexpected D04 lifecycle command")
        op, a, b, c = self.commands.popleft()
        self.seq += 1
        require(frame == mcu.build_frame(mcu.CMD_MAP[op], self.seq, p1=a, p2=b, p3=c),
                f"Unexpected D04 command, expected {op}")
        self.pending.append((self.seq, at))
        self.rows.clear()
        self.last.clear()

    def receive(self, row, rx):
        import Machine_FreeRTOS as mcu

        self.check_time(rx)
        if "ack_cmd" in row:
            require(self.pending and row["ack_result"] == "accepted", "Unexpected queue ACK")
            seq, tx = self.pending.popleft()
            check_control(row, mcu.CMD_QUEUE_ACK, seq)
            require(rx >= tx, "ACK before command")
            return
        app.check_status(row, self.session)
        counters = tuple(row[k] for k in COUNTERS)
        require("Dispense_result" not in row and all(self.first <= n <= self.seq for n in counters),
                "Unexpected startup or shutdown activity")
        second = int("cmd_depth" not in row)
        if not second:
            require(all(1200 <= row[k] <= 6006 for k in ("Pressure_P", "Pressure_R")),
                    "D04 pressure outside positive envelope")
        self.sent[second] += 1
        if self.pending or self.commands or counters != (self.seq,) * 4 or row.get("cmd_depth", 0):
            self.rows.clear()
            self.last.clear()
            return
        self.rows.append(row)
        self.last[second] = rx

    def ready(self, at):
        """A partial window or pressure transient is not a settled step."""
        self.check_time(at)
        step = self.steps[0]
        if self.commands or self.pending or len(self.last) != 2:
            return False
        if any(not 0 <= at - rx < 2_500_000_000 for rx in self.last.values()):
            return False
        n = 6 if step.name == "enable" else 3
        pressure = [r for r in self.rows if "cmd_depth" in r]
        targets = step.targets if step.active else AMBIENT
        return (min(len(pressure), len(self.rows) - len(pressure)) >= n
                and all(abs(value - target) <= 44 for row in pressure[-n:]
                        for value, target in zip((row["Pressure_P"], row["Pressure_R"]), targets)))

    def settle(self, name, at):
        self.check_time(at)
        step = self.steps.popleft()
        require(step.name == name and not self.commands and not self.pending and len(self.last) == 2
                and all(0 <= at - rx < 2_500_000_000 for rx in self.last.values()), "Unverified D04 stage")
        n = 6 if name == "enable" else 3
        for chunk in (0, 1):
            rows = [r for r in self.rows if ("cmd_depth" not in r) == chunk][-n:]
            require(len(rows) == n, "Incomplete status window")
            for row in rows:
                if chunk:
                    xyz = self.returned or (500, 500, 500)
                    if name not in ("initial", "motors"):
                        require(tuple(row[k] for k in "XYZ") == xyz, "Unexpected gantry endpoint")
                    if name == "home":
                        require((row["P"], row["R"]) == (app.HOME, app.HOME), "Regulators not homed")
                    require((row["print_active"], row["refuel_active"]) == (step.active,) * 2,
                            "Wrong regulator state")
                else:
                    actual = (row["Pressure_P"], row["Pressure_R"])
                    expected = step.targets if step.active else AMBIENT
                    require((row["Tar_print"], row["Tar_refuel"]) == step.targets
                            and all(abs(a - b) <= 44 for a, b in zip(actual, expected))
                            and row["drop_remain"] == 0 and row["drop_total"] == (40 if self.returned else 0),
                            "Unsettled pressure or unexpected drops")
                    if name == "widths":
                        require((row["Print_width"], row["Refuel_width"], row["Disp_freq"]) == (1300, 3000, 20),
                                "Wrong Water timing")
        self.at, self.first = at, self.seq
        self.rows.clear()
        self.last.clear()
        if self.steps:
            self.commands.extend(self.steps[0].commands)


class Adapter:
    """Connect one simulated app reader to the fixed startup, array and shutdown."""

    def __init__(self, collector, hello, watch):
        self.collector, self.hello, self.watch = collector, hello, watch
        collector.hello = hello
        self.board = collector.controller.machine
        self.trace = collector.trace
        self.window = None
        self.rack = self.slot = self.head = None
        self.replies = deque()
        self.closed = self.confirmed = self.uncertain = False
        self.confirm_stage = None
        self.service_delivery = None

    def check(self):
        require(not self.closed and self.collector.failure is None, "D04 session stopped")
        self.watch()
        reader = self.collector.reader
        require(self.board.reader is reader and reader.generation == self.collector.generation
                and reader.ser is self.board.ser, "D04 reader changed")

    def before_write(self, frame):
        try:
            self._write(frame)
        except Exception as exc:
            self.collector.stop(exc)
            raise

    def _write(self, frame):
        import Machine_FreeRTOS as mcu
        self.check()
        require(not self.replies, "Command before control reply")
        now = monotonic_ns()
        if not self.trace.events:
            session = self.board._regulator_session
            check_hello(frame, session, self.hello)
            self.collector.session = session
            self.trace.record("hello", bytes(frame))
            self.window = StageMonitor(session, now)
            self.replies.append((mcu.HELLO_ACK, self.hello))
        elif self.window is None:
            require(self.confirmed or not self.collector.guard.index, "Awaiting gripper confirmation")
            self.collector.before_write(frame)
        else:
            if self.collector.returned:
                self.verify_return()
            if self.window.steps:
                require(self.board._regulator_session == self.collector.session, "D04 session changed")
                self.window.write(frame, now)
            else:
                require(self.collector.returned and not self.uncertain
                        and frame == mcu.build_frame(mcu.GOODBYE, self.hello+1), "Premature disconnect")
                self.replies.extend((code, self.hello+1) for code in (mcu.BYE_ACK, mcu.BYE_DONE))
            self.trace.write(frame, self.collector.reader, self.collector.controller.model.experiment_model)

    def delivery(self, row):
        import Machine_FreeRTOS as mcu

        try:
            self.check()
            if self.window is None:
                return self.collector.delivery(row)
            self.trace.delivery(row)
            require(row["__host_rx_generation"] == self.collector.generation, "Stale reader")
            if self.replies:
                code, seq = self.replies.popleft()
                check_control(row, code, seq)
                self.closed = code == mcu.BYE_DONE
            else:
                self.window.receive(row, row["__host_rx_monotonic_ns"])
        except Exception as exc:
            self.collector.stop(exc)
            raise

    def _idle(self):
        # A new status may arrive during the final lease and configuration
        # checks. Only service pending deliveries, never reissue the step.
        deadline = monotonic_ns() + 2_500_000_000
        while True:
            self.check()
            rx = self.collector.reader.receive_snapshot()
            require(not self.replies and not self.board._pending_acks and self.board.check_if_all_completed()
                    and not rx["delivery_failed"] and not rx["stopped"] and rx.get("last_rejection_ns") is None
                    and monotonic_ns() < deadline, "Reader or queue busy at session boundary")
            if (rx["processed_count"] == rx["frame_count"] and not rx["buffered_bytes"]
                    and not rx["read_backlog"] and not rx.get("decoding")):
                return
            require(self.service_delivery is not None, "Reader or queue busy at session boundary")
            self.service_delivery()

    def settled(self, name):
        self._idle()
        self.window.settle(name, monotonic_ns())
        self.trace.record("settled", name)

    def water(self):
        self._idle()
        require(not self.window.steps and self.collector.route is None and self.collector.geometry is not None
                and self.board.homed, "Missing startup or geometry")
        self.trace.record("water", self.window.seq)
        self.window = None

    def handoff(self, name):
        self.check()
        self.collector.handoff(name)
        if name == "loaded" and self.confirm_stage is not None:
            self.confirm_stage("loaded")
        if name == "ready":
            self.uncertain = True
            self.rack = self.collector.controller.model.rack_model
            self.slot = self.rack.slots[0]
            self.head = self.slot.printer_head
            require(self.collector.route.frontier == sum(len(s.commands) for s in START), "Wrong startup frontier")

    def confirm_open(self, prompt, *, verify_open=None):
        self.check()
        require(self.uncertain and not self.confirmed and prompt == "OPEN" and self.collector.guard.index == 1
                and not self.collector.acks and self.board._gripper_ack_required,
                "Unverified first Open")
        if self.confirm_stage is not None:
            self.confirm_stage("open")
        # Saving the decision can queue new reports. Observe them while
        # the transfer is still blocked, before recording the boundary.
        if verify_open is not None:
            verify_open()
        self.trace.record("confirmed", prompt)
        self.confirmed = True

    def verify_return(self):
        """Keep the original inventory bound through GRIPPER_OFF and GOODBYE."""
        c = self.collector.controller
        rack = c.model.rack_model
        plate = self.collector.route.plate
        require(self.collector.returned and rack is self.rack and rack.slots[0] is self.slot
                and self.slot.printer_head is rack.expected_slot_printer_heads[0] is self.head
                and self.head.printer_head_id == plate.head and self.head.get_stock_id() == plate.stock
                and not self.slot.locked and rack.gripper_printer_head is rack.expected_gripper_printer_head is None
                and rack.gripper_slot_number is rack.expected_gripper_slot_number is None
                and all(s.printer_head is None or s.printer_head.printer_head_id != plate.head
                        for s in rack.slots[1:])
                and not c.rack_recovery_required() and not c._rack_in_use(), "Unverified D04 rack return")

    def shutdown(self, *, clear):
        try:
            self._idle()
            require(self.uncertain and self.confirmed and clear is True, "Uncertain head or clearance")
            self.verify_return()
            if self.confirm_stage is not None:
                self.confirm_stage("withdrawn")
            capture = self.collector
            route = capture.route
            receipt = d04.observe_boundary(route, capture.controller, capture.profile, capture.bounds, "returned")
            require(receipt == ("returned", route.withdrawn, capture.parked), "Changed D04 withdrawal")
            # Deliver any reports received during the final operator check
            # against the returned route, before starting the shutdown clock.
            self._idle()
        except Exception as exc:
            self.collector.stop(exc)
            raise
        self.trace.record("shutdown", route.withdrawn)
        self.window = StageMonitor(self.collector.session, monotonic_ns(), returned=route.withdrawn,
                                   frontier=route.frontier + len(route.commands))
        self.uncertain = False


def review_application(route, events, reopened):
    """Reframe one continuous reader stream. Never renumber the callback evidence."""
    import Machine_FreeRTOS as mcu

    recipe = route.recipe
    events = tuple(events)
    traffic = list(array_replay._traffic(events, recipe, report_split=True))
    require(traffic and traffic[0][1] == "hello", "Missing initial HELLO")
    start, _, frame = traffic[0]
    check_hello(frame, recipe.session, recipe.hello)
    before = StageMonitor(recipe.session, start)
    active = before
    body = []
    confirmed = opened = open_ack = False
    replies = deque([(mcu.HELLO_ACK, recipe.hello)])
    closing = False
    for at, kind, value in traffic[1:]:
        if active is None:
            if kind == "shutdown":
                require(value == route.withdrawn and confirmed, "Missing confirmed pickup or withdrawal")
                active = StageMonitor(recipe.session, at, returned=value, frontier=route.frontier + len(route.commands))
            elif kind == "confirmed":
                require(value == "OPEN" and open_ack and not confirmed, "Unexpected gripper confirmation")
                confirmed = True
            else:
                if kind in ("write", "split_write") and not confirmed:
                    require(not opened and value[0][2] == mcu.CMD_MAP["OPEN_GRIPPER"], "Motion before confirmation")
                    opened = True
                if kind == "frame" and opened and value[0][0] == mcu.CMD_QUEUE_ACK:
                    open_ack = True  # _assess verifies the actual sequence and result.
                body.append((at, kind, value))
        elif replies:
            require(kind == "frame", "Missing connection reply")
            check_control(mcu.SerialReader._parse_ack(value[0]), *replies.popleft())
        elif kind == "water":
            require(active is before and not active.steps and active.seq == value == route.frontier,
                    "Startup did not reach the route")
            active = None
        elif kind == "settled":
            active.settle(value, at)
        elif kind == "write":
            frame, saved = value
            require(saved == (recipe.initial if active is before else reopened), "Progress changed outside route")
            if active.steps:
                active.write(frame, at)
            else:
                require(active is not before and not closing and frame == mcu.build_frame(mcu.GOODBYE, recipe.hello+1),
                        "Unexpected disconnect")
                replies.extend((code, recipe.hello+1) for code in (mcu.BYE_ACK, mcu.BYE_DONE))
                closing = True
        elif kind == "frame":
            payload, rx = value
            if payload[0] == mcu.CMD_STATUS:
                row, _, _, _ = array_replay._status(payload[1:], recipe.session)
            else:
                row = mcu.SerialReader._parse_ack(payload)
            active.receive(row, rx)
        else:
            raise ValueError("Unexpected session event")
    require(closing and not replies and traffic[-1][1] == "frame", "Missing verified shutdown")
    result = d04_replay._assess(route, events, reopened, body)
    total = tuple(map(sum, zip(before.sent, result["printing"]["sent"], active.sent)))
    result.update(session_sent=total, startup_commands=before.seq,
                  shutdown_commands=active.seq - route.frontier - len(route.commands))
    return result


def assess(route, events, reopened, pressure, *, review=None):
    result = (review or review_application)(route, events, reopened)
    require(len(pressure["runs"]) == 3 and pressure["runs"][1] == route.recipe.hello, "Wrong recorder HELLO")
    resources = array_resources.resources(**pressure, sent=result["session_sent"])
    result.update(resources=resources, coverage=array_resources.coverage(resources, pressure["boot"]))
    return result
