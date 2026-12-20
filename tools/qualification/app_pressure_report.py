"""Fixed LC-001 workloads and offline replay of interleaved status frames (no Qt)."""

from dataclasses import dataclass

from .app_mcu_report import STATUS_FIELDS, empty, healthy


SUITE = "app_pressure_v1"
STARTUP = "attended-startup"
SUSTAINED = "attended-sustained"
PAIRS = 200
DISPENSE_SECONDS = 30
FIELDS = (*STATUS_FIELDS, "Pause_after_seq32", "Regulator_motion", "Pressure_P", "Pressure_R",
          "Tar_print", "Tar_refuel", "P", "R", "print_active", "refuel_active", "Print_width",
          "Refuel_width", "Disp_freq", "drop_total", "drop_remain")
HOME = 1000 // 4  # HOME_PR_BOTH and StepperLimitPolicy::finalHomeBackoffSteps
AMBIENT = 1638
PRINT, REFUEL, PRESET, VACUUM = 2512, 2075, 2293, 764
ON = (("REGULATE_PRESSURE_P", 0, 0, 0), ("REGULATE_PRESSURE_R", 0, 0, 0))
OFF = (("DEREGULATE_PRESSURE_P", 0, 0, 0), ("DEREGULATE_PRESSURE_R", 0, 0, 0))


@dataclass(frozen=True)
class Step:
    name: str
    commands: tuple
    active: bool
    targets: tuple
    timeout: int = 12


def steps(action):
    # This is also the exact UART allowlist. No arbitrary count, target, axis or retry.
    ambient = (AMBIENT, AMBIENT)
    working = (PRINT, REFUEL)
    home = Step("home", (("HOME_PR_BOTH", 10000, 1000, 1000),), False, ambient, 36)
    print_only = Step("print", (("ABSOLUTE_PRESSURE_P", PRINT, 0, 0),), True, (PRINT, AMBIENT))
    refuel = Step("refuel", (("ABSOLUTE_PRESSURE_R", REFUEL, 0, 0),), True, working)
    if action == STARTUP:
        return (home, Step("enable", ON, True, ambient), print_only, refuel,
                Step("pause", OFF, False, working),
                Step("preset", (("ABSOLUTE_PRESSURE_P", PRESET, 0, 0),), False, (PRESET, REFUEL)),
                Step("restart", ON, True, (PRESET, REFUEL)),
                Step("vacuum", (("REFUEL_VACUUM_ENTER", VACUUM, 20000, 5000),), True, (PRESET, VACUUM), 45),
                Step("ambient", (("REFUEL_VACUUM_SET_TARGET", AMBIENT, 0, 0),), True, (PRESET, AMBIENT)),
                Step("restore", (("REFUEL_VACUUM_EXIT", REFUEL, 0, 0),), True, (PRESET, REFUEL), 36),
                Step("stop", OFF, False, (PRESET, REFUEL)))
    if action == SUSTAINED:
        return (home, Step("preset-both", (*print_only.commands, *refuel.commands), False, working),
                Step("enable-both", ON, True, working),
                Step("widths", (("SET_WIDTH_P", 1300, 0, 0), ("SET_WIDTH_R", 3000, 0, 0)), True, working),
                Step("dispense", (("DISPENSE", PAIRS, 20, 0),), True, working, DISPENSE_SECONDS),
                Step("stop", OFF, False, working))
    raise ValueError("Unknown app pressure scope")


def check_status(e, session):
    motion = e.get("Regulator_motion") or {}
    if (not session or motion.get("session") != session or motion.get("state") != 0
            or motion.get("fault_id") != 0 or e.get("Transport_paused") != 0
            or e.get("Pause_watermark_reached") != 0 or e.get("Pause_after_seq32") != 0
            or ("cmd_depth" in e and not healthy(e))):
        raise ValueError("Unhealthy transport, wrong session or regulator fault")


def settled(step, frames, seq, action):
    # Each half of the status stream must independently follow retirement.
    done = [e for e in frames if all(e.get(k) == seq for k in STATUS_FIELDS[1:5])]
    pressure = [e for e in done if "cmd_depth" in e]
    position = [e for e in done if "P" in e]
    n = 6 if step.name == "enable" else 3
    if min(len(pressure), len(position)) < n:
        return False
    total = PAIRS if action == SUSTAINED and step.name in ("dispense", "stop") else 0
    for e in position[-n:]:
        if (e["print_active"], e["refuel_active"]) != (step.active, step.active):
            return False
        if step.name == "home" and (e["P"], e["R"]) != (HOME, HOME):
            return False
    for e in pressure[-n:]:
        if (not empty(e) or (e["Tar_print"], e["Tar_refuel"]) != step.targets
                or e["drop_total"] != total or e["drop_remain"] != 0):
            return False
        if step.name in ("widths", "dispense") and (e["Print_width"], e["Refuel_width"]) != (1300, 3000):
            return False
        if step.name == "dispense" and e["Disp_freq"] != 20:
            return False
        if step.active or step.name in ("initial", "home"):
            # Observation tolerance only. Never change the MCU's admission checks.
            for actual, target in zip((e["Pressure_P"], e["Pressure_R"]), step.targets):
                if abs(actual - target) > (120 if target == VACUUM else 44):
                    return False
    return True


def check_window(step, frames):
    if step.name in ("enable", "print"):
        for e in frames:
            if "P" in e and (e["R"] != HOME or (step.name == "enable" and e["P"] != HOME)):
                raise ValueError("Unrequested regulator position change")
    if step.name == "dispense":
        samples = [e for e in frames if "drop_total" in e]
        counts = [e["drop_total"] for e in samples]
        if (counts != sorted(counts) or any(not 0 <= v <= PAIRS for v in counts)
                or not any(0 < v < PAIRS for v in counts)):
            raise ValueError("Missing or invalid continuous dispense progress")


def analyze(events, action):
    """Independently replay the authorized command order, acceptance and retirement."""
    return _analyze_steps(events, action, steps(action))


def _analyze_steps(events, action, plan):
    cases = ["initial", *(s.name for s in plan), "close"]
    if not events or any(a["at_ns"] > b["at_ns"] for a, b in zip(events, events[1:])):
        raise ValueError("Invalid pressure timeline")
    order = []
    for e in events:
        if not order or order[-1] != e["case"]:
            order.append(e["case"])
    if order != cases:
        raise ValueError("Missing or reordered pressure stage")
    status = [e for e in events if e["kind"] == "status"]
    controls = [e for e in events if e["kind"] != "status"]
    if (len(controls) != 5 + 2 * sum(len(s.commands) for s in plan)
            or [e["kind"] for e in controls[:2]] != ["tx_HELLO", "HELLO_ACK"]
            or [e["kind"] for e in controls[-3:]] != ["tx_GOODBYE", "BYE_ACK", "BYE_DONE"]
            or controls[0] != events[0] or controls[-1] != events[-1]
            or any(e["case"] != "initial" or e["seq"] != controls[0]["seq"] for e in controls[:2])
            or any(e["case"] != "close" or e["seq"] != controls[-1]["seq"] for e in controls[-3:])
            or controls[0]["seq"] == controls[-1]["seq"]):
        raise ValueError("Missing or mismatched app handshake")
    if (len({e["generation"] for e in status}) != 1 or
            any(a["rx"] >= b["rx"] for a, b in zip(status, status[1:]))):
        raise ValueError("Reader generation or frame order changed")
    for e in status:
        check_status(e, controls[0]["session"])
    initial = [e for e in status if e["case"] == "initial" and e["at_ns"] >= controls[1]["at_ns"]]
    if not settled(Step("initial", (), False, (AMBIENT, AMBIENT)), initial, 0, action):
        raise ValueError("Missing initial idle status")
    seq = 0
    checks = []
    for step in plan:
        rows = [e for e in events if e["case"] == step.name]
        sent = [e for e in rows if e["kind"] == "tx"]
        acks = [e for e in rows if e["kind"] == "accepted"]
        frames = [e for e in rows if e["kind"] == "status"]
        if (len(sent) != len(step.commands) or len(acks) != len(sent)
                or len(rows) != len(frames) + 2 * len(sent) or rows[0] != sent[0]
                or (rows[-1]["at_ns"] - rows[0]["at_ns"]) > step.timeout * 10**9):
            raise ValueError("Incomplete or late pressure stage " + step.name)
        for command, tx, ack in zip(step.commands, sent, acks):
            seq += 1
            if (tx["seq"] != seq or tuple(tx["command"]) != command or ack["seq"] != seq
                    or ack["at_ns"] < tx["at_ns"]):
                raise ValueError("Unexpected pressure command or acknowledgment")
        check_window(step, frames)
        if not settled(step, [e for e in frames if e["at_ns"] >= acks[-1]["at_ns"]], seq, action):
            raise ValueError("Unconfirmed pressure stage " + step.name)
        checks.append({"name": step.name, "pass": True, "details": {
            "last_completed": seq, "frames": len(frames), "elapsed_ms": (rows[-1]["at_ns"] - rows[0]["at_ns"]) // 10**6}})
    return checks
