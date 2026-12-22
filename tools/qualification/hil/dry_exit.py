"""Replay the proposed deliberate vacuum exit on the synthetic D03 clock only."""

from .. import app_pressure_report as app
from ..app_mcu_report import STATUS_FIELDS, evidence_bytes
from .batch import require

SOURCE = "synthetic-d03-exit-v2"
MASK = 0xffffffff


def _fields(record, *counters, **fixed):
    """Reject extra fields and JSON aliases such as True for an edge count."""
    require(isinstance(record, dict) and record.keys() == set(counters) | fixed.keys()
            and all(type(record[k]) is int and 0 <= record[k] <= MASK for k in counters)
            and all(evidence_bytes(record[k]) == evidence_bytes(v) for k, v in fixed.items()),
            "Malformed or unsuccessful EXIT evidence")


def _advance(old, new):
    return (new - old) & MASK


def _plausible(fence, last, elapsed):
    # At most one acquisition could already be in flight at a fence. Even
    # with that credit, a sparse ID sequence cannot cover a long silent gap.
    count = _advance(fence, last)
    return 0 < count <= elapsed and elapsed <= (count + 1) * 20


def _sample(row, vacuum):
    _fields(row, "id", "start_ms", "end_ms", "raw", mode="vacuum" if vacuum else "normal",
            result="valid")
    require(0 <= row["end_ms"] - row["start_ms"] <= 20, "Invalid refuel acquisition duration")
    if vacuum:
        require(abs(row["raw"] - app.AMBIENT) <= 8, "Ambient pair outside ready band")
    else:
        require(1200 <= row["raw"] <= 7000, "Normal raw sample outside rails")


def _terminal(proof, session, seq, ack, generation):
    """Offsets start at acceptance in this model. Real clocks need their own binding."""
    require(isinstance(proof, dict), "Missing D03 EXIT evidence")
    require(proof.keys() == {"identity", "handoff", "samples", "motion", "outcome"},
            "Incomplete or mixed EXIT record")
    identity, handoff, motion, outcome = (proof[key] for key in ("identity", "handoff", "motion", "outcome"))
    _fields(identity, "request_fence", source=SOURCE, session=session, reader=generation,
            origin="restore_close", seq=seq, saved=app.REFUEL, accepted_ns=ack)
    _fields(outcome, "decision_ms", "latest_id", phase="published", stop=None, fault=None, fresh_home=False,
            published=app.REFUEL, retirements=1, permission=True, busy=False,
            continuity_break=False, reject_delta=0)
    _fields(handoff, "switch_ms", "latest_id", ramp_complete=True, consecutive_ready=True,
            permission=True, active_vacuum=True, vent_closed=True, busy=False)
    slots = proof["samples"]
    require(isinstance(slots, list) and len(slots) == 4, "Expected exactly four R observations")
    _fields(motion, "open_ms", "arm_ms", "terminal_ms", "close_ms", "close_fence",
            "from_steps", "requested", "emitted", "settle_ticks", "timeout_ms",
            rate_hz=40000, target=500, end=500, live=500,
            vent_open=True, authorized=True, monitored=True, reason="complete", idle=True, limit=False,
            close_command=True, output_closed=True, slices=50, settle_uninterrupted=True)
    return check_observations(slots, identity["request_fence"], handoff["latest_id"], handoff["switch_ms"],
                              motion, outcome["decision_ms"], outcome["latest_id"])


def check_observations(slots, request_fence, handoff_id, switch, motion, decision, latest_id, *, board_clock=False):
    """Relative acquisition and motion bounds common to both clocks.

    Callers independently validate their envelopes, event sources and state flags.
    HAL and scheduler millisecond ticks can straddle a boundary on the board.
    """
    left, right, first, post = slots
    for i, slot in enumerate(slots):
        _sample(slot, i < 2)
    # ID zero is valid after wrap. Fences refer to starts, not read completions.
    next_start = _advance(request_fence, left["id"]) == 1
    same_tick = board_clock and next_start and left["start_ms"] == 0
    require((_plausible(request_fence, left["id"], left["end_ms"]) or same_tick and left["end_ms"] == 0)
            and _advance(left["id"], right["id"]) == 1 and right["id"] == handoff_id
            and (left["start_ms"] > 0 or same_tick)
            and left["start_ms"] <= left["end_ms"] <= right["start_ms"]
            and 0 < right["end_ms"] - left["end_ms"] <= 20
            and 0 <= switch - right["end_ms"] <= 20 and switch < 12000,
            "Unqualified or stale ambient handoff")
    require(_advance(right["id"], first["id"]) == 1 and first["start_ms"] >= switch
            and 0 < first["end_ms"] - right["end_ms"] <= 20
            and abs(first["raw"] - right["raw"]) <= 250, "Missing or invalid first ordinary R sample")

    require(first["end_ms"] <= motion["open_ms"] <= motion["arm_ms"] < motion["terminal_ms"] <= motion["close_ms"]
            and 0 < motion["requested"] == motion["emitted"] == abs(motion["from_steps"] - 500),
            "Unverified vented reset to 500")
    # Both cases use the configured R reset rate and one logical unit per STEP
    # transition. Check the reported budget against Stepper::recommendedWaitTimeoutMs.
    rate = motion["rate_hz"]
    # TIM14, prescaler 0, APB1 timer clock 90 MHz. The direct driver
    # floors ticks per transition. Allow an immediate first toggle and
    # two coarse ticks. Start at opening, before the driver is admitted.
    ticks = 90_000_000 // rate
    require((motion["terminal_ms"] - motion["open_ms"] + 2) * 90_000
            >= (motion["requested"] - 1) * ticks, "Impossible reset travel time")
    travel_ms = (motion["requested"] * 1000 + rate - 1) // rate
    require(motion["timeout_ms"] == min(30000, 4000 + travel_ms)
            and motion["terminal_ms"] - motion["arm_ms"] < motion["timeout_ms"],
            "Wrong reset budget or late terminal observation")
    close = motion["close_ms"]
    require(1000 <= motion["settle_ticks"] <= decision - close + (2 if board_clock else 0)
            and _plausible(first["id"], motion["close_fence"], close - first["start_ms"])
            and _plausible(motion["close_fence"], post["id"], post["end_ms"] - close)
            and post["id"] == latest_id
            and close < post["start_ms"] <= post["end_ms"] and 0 <= decision - post["end_ms"] <= 20,
            "Missing closure, settling or fresh post-closure sample")
    return dict(switch_ms=switch, reset_ms=motion["terminal_ms"], reset_steps=motion["end"],
                reset_elapsed_ms=motion["terminal_ms"] - motion["arm_ms"], timeout_ms=motion["timeout_ms"],
                closed_ms=close, settle_ticks=motion["settle_ticks"], published_ms=decision,
                sample_ids=[s["id"] for s in slots], raw=[s["raw"] for s in slots])


def width_retired(frames, seq, accepted, before=None):
    require(any(accepted < e["at_ns"] and (before is None or e["at_ns"] < before)
                and all(e[k] == seq for k in STATUS_FIELDS[1:5]) for e in frames),
            "Exit preceded width completion")


def check_order(rows, seq):
    """Check width retirement before the direct EXIT, independently of the observation clock."""
    tx_width, ack_width, tx_exit, ack_exit = [e for e in rows if e["kind"] != "status"]
    require([e["kind"] for e in (tx_width, ack_width, tx_exit, ack_exit)] == ["tx", "accepted"] * 2
            and [e["seq"] for e in (tx_width, ack_width, tx_exit, ack_exit)] == [seq - 1, seq - 1, seq, seq]
            and tx_width["command"] == ["SET_WIDTH_R", 3000, 0, 0]
            and tx_exit["command"] == ["REFUEL_VACUUM_EXIT", app.REFUEL, 0, 0],
            "Wrong Restore/Close commands")
    frames = [e for e in rows if e["kind"] == "status"]
    width_retired(frames, seq - 1, ack_width["at_ns"], tx_exit["at_ns"])
    return ack_exit["at_ns"], frames


def verify(rows, seq, session, proof):
    """Correlate the terminal observation with the untouched app trace."""
    at, frames = check_order(rows, seq)
    result = _terminal(proof, session, seq, at, frames[0]["generation"])
    seen = set()
    previous = {}
    # Each port needs a fresh conversion within 20 ms for continuity.
    # Once five normal samples have arrived, even the rolling average must
    # be inside the ordinary rails.
    normal_average_ms = proof["samples"][2]["end_ms"] + 4 * 20
    print_position = next(e["P"] for e in frames if "P" in e)
    motion = proof["motion"]
    position = motion["from_steps"]
    moved = False
    for e in frames:
        pressure = "cmd_depth" in e
        t = e["at_ns"] - at
        if pressure in previous:
            require(0 < t - previous[pressure] <= 85_000_000, "Restore status gap")
        previous[pressure] = t
        require(e["generation"] == frames[0]["generation"], "Changed EXIT reader")
        if t < 0:
            phase, current, completed, target = "width", seq - 1, seq - 1, app.VACUUM
        elif t < result["published_ms"] * 10**6:
            phase = ("approach" if t < result["switch_ms"] * 10**6 else
                     "reset" if t < result["closed_ms"] * 10**6 else "settle")
            current, completed, target = seq, seq - 1, app.AMBIENT
        else:
            phase, current, completed, target = "restored", seq, seq, app.REFUEL
        require(e["Current_command"] == e["Last_accepted"] == current
                and e["Last_completed"] == e["Last_retired"] == completed,
                "EXIT acknowledged or retired out of order")
        seen.add((phase, pressure))
        if pressure:
            # The reported average can still contain vacuum history after the switch.
            require(e["cmd_depth"] == 0 and e["Refuel_width"] == 3000 and e["Tar_refuel"] == target
                    and e["Tar_print"] == app.PRESET and abs(e["Pressure_P"] - app.PRESET) <= 44,
                    "Changed peer, width or premature target")
            if phase == "width":
                require(abs(e["Pressure_R"] - app.VACUUM) <= 120, "Vacuum lost before EXIT")
            floor = 1200 if t >= normal_average_ms * 10**6 else 240
            require(floor <= e["Pressure_R"] <= 7000, "Impossible average during EXIT")
        else:
            require(e["P"] == print_position, "Unexpected simulated print travel")
            require(e["print_active"] == 1 and e["refuel_active"] == int(phase not in ("reset", "settle")),
                    "Unexpected regulation state during EXIT")
            if motion["arm_ms"] * 10**6 <= t < motion["terminal_ms"] * 10**6:
                require(500 <= e["R"] <= position, "Wrong reset direction")
                moved |= e["R"] < position
                position = e["R"]
            if motion["terminal_ms"] * 10**6 <= t < result["published_ms"] * 10**6:
                require(e["R"] == 500, "Unconfirmed reset while settling")
    require(moved, "No observed reset progress")
    require(all((phase, half) in seen for phase in ("width", "approach", "reset", "settle", "restored")
                for half in (True, False)), "Missing EXIT phase or status half")
    return result
