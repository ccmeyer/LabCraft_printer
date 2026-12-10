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


def score_search_contact(lines, move, gap, threshold):
    """Score only this pull's measured edges and latched fault, after queue verification."""
    records = [s for s in lines if s.startswith(("[YFrame]", "[Driver1Y]", "[YSearch]"))]
    armed = f"[YSearch] armed seq={move} SGTHRS={threshold} TCOOLTHRS=1000"
    if records[:2] != [armed, f"[Driver1Y] dispatch=xy seq={move}"]:
        raise ValueError("Missing measurement dispatch")
    records = records[1:]
    speed_line = next((s for s in records if s.startswith("[YSearch] speed")), None)
    speed = re.fullmatch(rf"\[YSearch\] speed seq={move} TSTEP=(\d+) stealth=1", speed_line or "")
    if speed_line and (not speed or not 0 < int(speed[1]) <= 1000):
        raise ValueError("Invalid StallGuard speed evidence")
    tail = records[2:] if speed_line and records[1] == speed_line else records[1:]
    if len(tail) != 3:
        raise ValueError("Missing or extra contact evidence")
    crossing = re.fullmatch(rf"\[YFrame\] crossing=(\d+) gap={gap} peak=2000 margin=1000", tail[0])
    stop = re.fullmatch(rf"\[Driver1Y\] (PG15|guard) timer-stop seq={move} x=(\d+) y=(\d+)", tail[1])
    if not crossing or not stop:
        raise ValueError("Missing optical or stopped-edge record")
    edge, x, y = int(crossing[1]), int(stop[2]), int(stop[3])
    tripped = stop[1] == "PG15"
    reason = "PG15 DIAG" if tripped else "no DIAG at edge cap"
    if tail[2] != f"[Driver1Y] fault={reason}; position invalid; reset and re-home required":
        raise ValueError("Unexpected motion fault")
    total = 3200 + gap + ENDPOINT_RESERVE + MISSED_TRIP_MARGIN
    if not 0 <= x < 256 or not 0 < y < total or abs(x * total - y * 256) > total:
        raise ValueError("Invalid diagonal edge counts")
    if (y >= 2700 and not speed) or (edge and not (3104 <= edge <= 3296 and edge <= y)):
        raise ValueError("Missing speed or optical reference")
    after = y-edge if edge else None
    if not tripped:
        if not edge or after != gap + MISSED_TRIP_MARGIN:
            raise ValueError("Cutoff does not match the optical crossing")
        outcome = "miss"
    elif not edge:
        if y >= 3296:
            raise ValueError("Missing optical crossing")
        outcome = "early"
    elif after < gap:
        outcome = "early"
    elif after < gap + MISSED_TRIP_MARGIN:
        outcome = "hit"
    else:
        raise ValueError("DIAG beyond the local cutoff")
    return dict(result=outcome, diag=tripped, move_seq=move, optical_edge=edge or None,
                tstep=int(speed[1]) if speed else None, stopped_x=x, stopped_y=y,
                edges_after_crossing=after, edges_after_expected_contact=after-gap if edge else None)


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
