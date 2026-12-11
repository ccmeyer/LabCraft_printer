"""Offline review of one native DRIVER1 trial. This tool cannot open a UART."""

import argparse
import json
import re
from pathlib import Path


def check_debug(lines, *, move, x_edges, y_edges):
    if not 0 < move < 0xffffffff or not 0 <= x_edges <= 0xffffffff or not 0 < y_edges <= 0xffffffff:
        raise ValueError("Invalid authorized command or edge limits")
    ready = "[Driver1Y] setup=ready uart=ok op=0 SGTHRS=20 TCOOLTHRS=1000"
    transmitted = "[Driver1Y] shared2208=transmitted"
    tripped = "[Driver1Y] fault=PG15 DIAG; position invalid; reset and re-home required"
    path = "xy" if x_edges else "y"
    dispatch = f"[Driver1Y] dispatch={path} seq={move}"
    expected = [ready, transmitted] if x_edges else [ready]
    expected.extend([dispatch, "timer-stop", tripped])
    observed = []
    edges = None
    boots = 0
    for raw in lines:
        line = raw.rstrip("\r\n")
        if line.startswith("PE8_BIAS "):
            boots += 1
            if observed or boots != 1:
                raise ValueError("Unexpected boot in this trial's log")
        if "[Driver1Y]" in line:
            if boots != 1:
                raise ValueError("Missing start of the trial's MCU boot")
            prior = re.fullmatch(r"\[Driver1Y\] dispatch=(?:y|xy) seq=(\d+)", line)
            if prior and int(prior[1]) < move and dispatch not in observed and ready in observed:
                continue  # A preceding, separately authorized setup move in the same boot.
            stop = re.fullmatch(r"\[Driver1Y\] PG15 timer-stop seq=(\d+) x=(\d+) y=(\d+)", line)
            if stop:
                seq, x, y = map(int, stop.groups())
                if seq != move or not 0 < y < y_edges or not (0 < x < x_edges if x_edges else x == 0):
                    raise ValueError("Timer stop does not belong to the bounded, partially executed move")
                edges = {"x": x, "y": y}
                line = "timer-stop"
            observed.append(line)
    if observed != expected or edges is None:
        raise ValueError("Missing, extra or out-of-order DRIVER1 setup or PG15 fault")
    return edges


MISSED_TRIP_MARGIN = 1000
ENDPOINT_RESERVE = 96 + 64  # switch crossing tolerance plus planner tail


def check_frame(lines, boot_line, move, gap, *, legacy=False):
    """Score the home-side recipe independently of the historical two-pull format."""
    if move != 6 or type(gap) is not int or gap % 2 or not 800 <= gap <= 1800:
        raise ValueError("Invalid home-side frame recipe")
    if any(s.startswith(("PE8_BIAS ", "[YFixture] boot=")) for s in lines):
        raise ValueError("MCU restarted during frame-stop trial")
    if lines.count(boot_line) != 1 or not re.fullmatch(r"\[YFrame\] hello=\d+ boot=\d+ inputs=0", boot_line):
        raise ValueError("Missing live handshake for the candidate SAFE boot")
    records = [s for s in lines if s.startswith(("[YFrame]", "[Driver1Y]"))]
    fault = next((s for s in records if s.startswith("[Driver1Y] fault=")), "")
    if fault and "fault=PG15 DIAG;" not in fault:
        raise ValueError(fault)
    crossing = [s for s in records if s.startswith("[YFrame] crossing=")]
    margin = 256 if legacy else MISSED_TRIP_MARGIN
    suffix = "" if legacy else f" margin={margin}"
    row = re.fullmatch(rf"\[YFrame\] crossing=(\d+) gap={gap} peak=2000{suffix}", crossing[0]) if len(crossing) == 1 else None
    if not row or not 3104 <= int(row[1]) <= 3296:
        raise ValueError("DIAG without a qualified optical crossing")
    edge = int(row[1])
    stop = [s for s in records if s.startswith("[Driver1Y] PG15 timer-stop")]
    trip = re.fullmatch(rf"\[Driver1Y\] PG15 timer-stop seq={move} x=(\d+) y=(\d+)", stop[0]) if len(stop) == 1 else None
    if not trip or not 0 < int(trip[1]) < 256:
        raise ValueError("Missing coordinated timer stop")
    y = int(trip[2])
    if y < edge + gap:
        raise ValueError(f"Early DIAG at {y-edge} edges after crossing; expected contact at {gap}")
    if y >= edge + gap + margin:
        raise ValueError("DIAG at or beyond the missed-trip cutoff")
    total_y = 3200 + gap + ENDPOINT_RESERVE + margin
    if abs(int(trip[1]) * total_y - y * 256) > total_y:
        raise ValueError("Stopped X and Y counts do not match the diagonal")
    expected = [boot_line, "[Driver1Y] setup=ready uart=ok op=0 SGTHRS=20 TCOOLTHRS=1000",
                "[Driver1Y] shared2208=transmitted", f"[Driver1Y] dispatch=xy seq={move-1}",
                f"[Driver1Y] dispatch=xy seq={move}", crossing[0], stop[0],
                "[Driver1Y] fault=PG15 DIAG; position invalid; reset and re-home required"]
    if records != expected:
        raise ValueError("Unexpected dispatch, restart or out-of-order frame-stop evidence")
    return dict(move_seq=move, accepted_successor=move+1, optical_edge=edge, gap_edges=gap,
                timer_stop_edges={"x": int(trip[1]), "y": y}, edges_after_crossing=y-edge,
                edges_after_expected_contact=y-edge-gap, missed_trip_margin_edges=margin)


def search_speed(line, move, rate):
    m = re.fullmatch(rf"\[YSearch\] speed seq={move} TSTEP=(\d+) stealth=1", line)
    if not m or not 1350000//rate <= int(m[1]) <= 1650000//rate:
        raise ValueError("Invalid StallGuard speed evidence")
    return int(m[1])


CONTACT_TOLERANCE_EDGES = 20


def score_search_contact(lines, move, gap, threshold, rate, *, tolerance=0):
    """Use raw optical timing, independently debounced crossing and pre-cleanup STEP counts."""
    records = [s for s in lines if s.startswith(("[YFrame]", "[Driver1Y]", "[YSearch]", "[YTiming]"))]
    armed = f"[YSearch] armed seq={move} SGTHRS={threshold} TCOOLTHRS=1000"
    # Archived receipts use 800. The live grant binds the calibrated 708-edge reference.
    if type(gap) is not int or gap not in (708, 800) or rate not in (2000, 7589) or records[:2] != [armed, f"[Driver1Y] dispatch=xy seq={move}"]:
        raise ValueError("Missing measurement dispatch")
    if type(tolerance) is not int or tolerance not in (0, CONTACT_TOLERANCE_EDGES) or (tolerance and gap != 708):
        raise ValueError("Unsupported contact reference tolerance")
    tail = records[2:]
    tstep = None
    if tail and tail[0].startswith("[YSearch] speed"):
        tstep = search_speed(tail.pop(0), move, rate)
    if len(tail) != 3:
        raise ValueError("Missing or extra contact evidence")
    timing = re.fullmatch(rf"\[YTiming\] seq={move} raw=(\d+) confirmed=(\d+) hz=(\d+) switch_us=(\d+) contact_us=(\d+)", tail[0])
    stop = re.fullmatch(rf"\[Driver1Y\] (PG15|guard) timer-stop seq={move} x=(\d+) y=(\d+)", tail[1])
    if not timing or not stop:
        raise ValueError("Missing optical or stopped-edge record")
    raw, confirmed, hz, switch_us, contact_us = map(int, timing.groups())
    tripped = stop[1] == "PG15"
    reason = "PG15 DIAG" if tripped else "no DIAG at edge cap"
    if tail[2] != f"[Driver1Y] fault={reason}; position invalid; reset and re-home required":
        raise ValueError("Unexpected motion fault")
    x, y = int(stop[2]), int(stop[3])
    if (not 0 <= x < 256 or not 0 <= y < 5160 or abs(x*5160-y*256) > 5160 or
            (y >= 3050 and (not tstep or not rate*95//100 <= hz <= rate*105//100))):
        raise ValueError("Invalid diagonal edge counts or speed")
    absent = 0xffffffff
    if raw:
        if not 3104 <= raw <= min(y, 3296) or switch_us == absent:
            raise ValueError("Invalid raw optical edge or timer")
        if not confirmed and switch_us > 22000:
            raise ValueError("Missing debounced optical edge")
        if confirmed and not (raw < confirmed <= y and
                              rate*0.012-2 <= confirmed-raw <= rate*0.022+2):
            raise ValueError("Invalid debounced optical edge")
    elif confirmed or y >= 3296 or switch_us != absent:
        raise ValueError("Missing optical reference")
    after = y - raw - gap if raw else None
    if after is not None and after >= 0:
        if not confirmed or not 0 <= after <= 128 or contact_us == absent or contact_us > switch_us:
            raise ValueError("Missing bounded expected-contact timing")
        # Check the recorded time over the gap bound to this firmware and receipt.
        if not 0.94*gap*1e6/rate <= switch_us-contact_us <= 1.06*gap*1e6/rate:
            raise ValueError("Optical-to-contact speed inconsistent with the requested profile")
        if abs(contact_us - after*1e6/rate) > (4*1e6/rate + 100):
            raise ValueError("Stop time disagrees with emitted edges")
    elif contact_us != absent:
        raise ValueError("Stop time precedes expected contact")
    elif after is not None and -tolerance <= after < 0:
        expected_us = (y - raw) * 1000000 // rate
        if not confirmed or not expected_us * 94 // 100 <= switch_us <= expected_us * 106 // 100:
            raise ValueError("Unverified switch-to-stop timing within contact tolerance")
    if not tripped:
        if after != 128:
            raise ValueError("Cutoff does not match the optical crossing")
        result = "miss"
    elif after is None or after < -tolerance:
        result = "early"
    elif after < 0:
        result = "hit"
    elif after >= 128:
        raise ValueError("Ambiguous DIAG at local cutoff")
    else:
        result = "hit" if after <= 64 and contact_us <= (64000000+rate-1)//rate else "late"
    return dict(result=result, diag=tripped, move_seq=move, raw_edge=raw or None,
                within_contact_tolerance=result == "hit" and abs(after) <= tolerance,
                optical_edge=confirmed or None, measured_y_hz=hz or None, tstep=tstep, stopped_x=x, stopped_y=y,
                switch_to_stop_us=None if switch_us == absent else switch_us,
                expected_contact_to_stop_us=None if contact_us == absent else contact_us,
                edges_after_crossing=y-raw if raw else None, edges_after_expected_contact=after)


X_SOURCES = ("X-right PE2 DIAG", "X-left PE3 DIAG", "both X DIAG")


def x_arm(lines, number, setting, reference, cutoff):
    rows = [s for s in lines if s.startswith("[XSearch] pair=")]
    pattern = (rf"\[XSearch\] pair={number} right={setting} left={setting} "
               rf"counts=(\d+),(\d+)/(\d+),(\d+)/(\d+),(\d+) ref={reference or 0} cap={cutoff}")
    row = re.fullmatch(pattern, rows[0]) if len(rows) == 1 else None
    if not row:
        raise ValueError("Missing matching dual-X threshold or contact reference")
    r, l, rr, rl, lr, ll = map(int, row.groups())
    if max(r, l, rr, rl, lr, ll) > 255 or (rr, rl, lr, ll) != ((r+6) % 256, l, rr, (l+6) % 256):
        raise ValueError("Invalid independent X write counters")
    return list(map(int, row.groups()))


def x_speed(line, seq, rate):
    row = re.fullmatch(rf"\[XSearch\] speed seq={seq} right=(\d+) left=(\d+) stealth=1", line)
    if not row or not all(1350000//rate <= int(n) <= 1650000//rate for n in row.groups()):
        raise ValueError("Expected two in-band X driver speed readings")
    return list(map(int, row.groups()))


def x_stop(lines, seq, *, allow_guard=False):
    stops = [s for s in lines if " timer-stop seq=" in s]
    row = re.fullmatch(rf"\[Driver1Y\] (.+) timer-stop seq={seq} x=(\d+) y=(\d+)", stops[0]) if len(stops) == 1 else None
    if not row or not (row[1] in X_SOURCES or (allow_guard and row[1] == "guard")):
        raise ValueError("Missing unique X DIAG or local cutoff")
    reason = "no DIAG at edge cap" if row[1] == "guard" else row[1]
    if ([s for s in lines if s.startswith("[Driver1Y] fault=")] !=
            [f"[Driver1Y] fault={reason}; position invalid; reset and re-home required"] or
            [s for s in lines if s.startswith("[DualX] inhibited")] != ["[DualX] inhibited xr=1 xl=1 y=1"]):
        raise ValueError("Missing matching X fault or bridge inhibition")
    return row[1], int(row[2]), int(row[3])


def score_x_contact(lines, move, search, pull):
    rate = search.rate
    ref = search.reference
    cap = ref + 128 if ref else search.HARD_CAP
    counters = x_arm(lines, pull.number, pull.threshold, ref, cap)
    armed = f"[XSearch] armed seq={move} SGTHRS={pull.threshold} TCOOLTHRS=1000"
    dispatch = f"[Driver1Y] dispatch=xy seq={move}"
    evidence_order = [s for s in lines if s.startswith(("[XSearch] pair=", "[XSearch] armed", "[Driver1Y] dispatch="))]
    if len(evidence_order) != 3 or not evidence_order[0].startswith("[XSearch] pair=") or evidence_order[1:] != [armed, dispatch]:
        raise ValueError("Unexpected arming or motion dispatch during X contact")
    if [s for s in lines if s.startswith("[DualX] dispatch=")] != [f"[DualX] dispatch={move} depth=1 accepted={move+1} retired={move-1}"]:
        raise ValueError("Queued successor absent at X dispatch")
    source, x, y = x_stop(lines, move, allow_guard=True)
    diag = source != "guard"
    timing = [s for s in lines if s.startswith("[XTiming]")]
    row = re.fullmatch(rf"\[XTiming\] seq={move} raw=(\d+) confirmed=(\d+) hz=(\d+) switch_us=(\d+) contact_us=(\d+)", timing[0]) if len(timing) == 1 else None
    if not row or x >= 5160 or y > 256 or abs(y*5160-x*256) > 5160:
        raise ValueError("Invalid X optical record or diagonal")
    raw, confirmed, hz, switch_us, contact_us = map(int, row.groups())
    measured = [s for s in lines if s.startswith("[XSearch] speed")]
    if len(measured) > 1 or (x >= 3050 and (not measured or not rate*.95 <= hz <= rate*1.05)):
        raise ValueError("Missing or inconsistent X speed")
    steps = x_speed(measured[0], move, rate) if measured else None
    witnesses = [s for s in lines if s.startswith(("[XSearch]", "[XSearch] armed", "[Driver1Y] dispatch=",
                    "[DualX] dispatch=", "[XTiming]", "[DualX] inhibited", "[Driver1Y] fault=")) or " timer-stop seq=" in s]
    stop_line = f"[Driver1Y] {source} timer-stop seq={move} x={x} y={y}"
    fault_name = source if diag else "no DIAG at edge cap"
    if witnesses != [evidence_order[0], armed, dispatch,
                     f"[DualX] dispatch={move} depth=1 accepted={move+1} retired={move-1}", *measured, timing[0],
                     "[DualX] inhibited xr=1 xl=1 y=1", stop_line,
                     f"[Driver1Y] fault={fault_name}; position invalid; reset and re-home required"]:
        raise ValueError("Unexpected or out-of-order X stop evidence")
    offset = x-raw if raw else None
    absent = 0xffffffff
    if (raw and (not 3104 <= raw <= min(x, 3296) or switch_us == absent) or
            confirmed and (not raw or confirmed > x or not rate*.012-2 <= confirmed-raw <= rate*.022+2) or
            not raw and (x >= 3296 or switch_us != absent) or
            raw and not confirmed and switch_us > 22000):
        raise ValueError("Invalid X optical crossing or debounce")
    if confirmed and abs(switch_us - offset*1e6/rate) > offset*1e6/rate*.06 + 4*1e6/rate:
        raise ValueError("X switch-to-stop time disagrees with STEP counts")
    if offset is not None and (offset > cap or (offset == cap and diag)):
        raise ValueError("DIAG at or beyond local cutoff")
    after = offset-ref if ref and offset is not None else None
    if after is not None and after >= 0:
        if (not confirmed or contact_us > switch_us or contact_us == absent or
                abs(contact_us-after*1e6/rate) > 4*1e6/rate+100):
            raise ValueError("Missing learned-reference timing")
    elif contact_us != absent:
        raise ValueError("Unexpected contact timestamp")
    if not diag:
        if not confirmed or offset != cap:
            raise ValueError("Unverified X cutoff")
        outcome = "miss"
    elif not confirmed:
        outcome = "early"
    elif ref is None and offset > search.MAX_REFERENCE:
        # A verified trip before the hard cutoff can guide tuning without setting the reference.
        outcome = "late"
    elif ref is None:
        outcome = "reference_sample" if offset >= search.MIN_REFERENCE else "early"
    elif after < -search.TOLERANCE:
        outcome = "early"
    else:
        outcome = "hit" if after < 0 or (after <= 64 and contact_us <= (64000000+rate-1)//rate) else "late"
    return dict(result=outcome, diag=diag, source=source, move_seq=move, write_counters=counters,
                raw_edge=raw or None, optical_edge=confirmed or None, measured_x_hz=hz, tstep=steps,
                stopped_x=x, stopped_y=y, switch_to_stop_us=None if switch_us == absent else switch_us,
                expected_contact_to_stop_us=None if contact_us == absent else contact_us,
                reference_edges=ref, cutoff_edges=cap, edges_after_crossing=offset, edges_after_expected_contact=after,
                within_contact_tolerance=outcome == "hit" and abs(after) <= search.TOLERANCE)


def check_queue(frames, move, *, boot=None):
    """Require actual queue status during the move and after latched retirement."""
    if type(move) is not int or not 1 <= move < 0xffffffff:
        raise ValueError("Invalid primary move sequence")
    follow = move + 1
    baseline, pending, stopped = False, False, False
    generation, last_rx = None, -1
    fields = ("Current_command", "Last_completed", "Last_accepted", "Last_retired", "cmd_depth")
    for frame in frames:
        if "cmd_depth" not in frame:
            continue  # Alternating position-only status is expected.
        rx = frame.get("rx")
        epoch = frame.get("generation")
        if (type(rx) is not int or rx <= last_rx or type(epoch) is not int or
                (boot is not None and epoch != boot) or
                (generation is not None and epoch != generation)):
            raise ValueError("Stale queue evidence or serial reconnect within a trial")
        generation, last_rx = epoch, rx
        if not all(type(frame.get(k)) is int and 0 <= frame[k] <= 0xffffffff for k in fields):
            raise ValueError("Incomplete queue status")
        paused = frame.get("Transport_paused")
        if type(paused) not in (int, bool) or paused not in (0, 1):
            raise ValueError("Missing transport pause state")
        current, completed, accepted, retired, depth = (frame[k] for k in fields)
        terminal = (current, accepted, retired, depth, paused) == (follow, follow, follow, 0, 1)
        if current == follow and not terminal:
            raise ValueError("Observed dispatch of the queued successor")
        if completed >= move or accepted > follow or (baseline and completed != move - 1):
            raise ValueError("Unexpected command completion, reset or additional admission")
        if (current, completed, accepted, retired, depth, paused) == (move-1, move-1, move-1, move-1, 0, 0):
            if pending:
                raise ValueError("Queue returned to its baseline after admission")
            baseline = True
        if baseline and (current, accepted, retired, depth, paused) == (move, follow, move-1, 1, 0):
            pending = True
        if stopped and not terminal:
            raise ValueError("Queue changed after latched retirement")
        if pending and terminal:
            stopped = True
    if not stopped:
        raise ValueError("Missing idle, queued successor or latched retirement evidence")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("move_seq", type=int)
    parser.add_argument("x_edges", type=int, help="Commanded active X edges, zero for direct Y")
    parser.add_argument("y_edges", type=int, help="Commanded active Y edges")
    parser.add_argument("boot_log", type=Path)
    parser.add_argument("queue_status_jsonl", type=Path)
    parser.add_argument("--frame-gap-edges", type=int, help="Measured home-side frame gap from the grant")
    parser.add_argument("--hello", type=int, help="Live handshake nonce from the trial receipt")
    parser.add_argument("--boot", type=int, help="Boot counter from candidate SAFE")
    args = parser.parse_args()
    with args.boot_log.open(encoding="ascii", errors="replace") as log:
        if args.frame_gap_edges is None:
            check_debug(log, move=args.move_seq, x_edges=args.x_edges, y_edges=args.y_edges)
        else:
            base = 3200 + args.frame_gap_edges + ENDPOINT_RESERVE
            margin = args.y_edges - base
            if args.hello is None or args.boot is None or args.x_edges != 256 or margin not in (256, MISSED_TRIP_MARGIN):
                parser.error("Supply the boot, HELLO nonce and commanded frame-trial edge counts")
            line = f"[YFrame] hello={args.hello} boot={args.boot} inputs=0"
            check_frame(log.read().splitlines(), line, args.move_seq, args.frame_gap_edges, legacy=margin == 256)
    with args.queue_status_jsonl.open(encoding="utf-8") as stream:
        check_queue((json.loads(line) for line in stream), args.move_seq, boot=args.boot)
    print("PG15 fault and queued-command retirement verified for this capture.")


if __name__ == "__main__":
    main()
