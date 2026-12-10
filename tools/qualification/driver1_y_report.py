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


def check_queue(frames, move):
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
    args = parser.parse_args()
    with args.boot_log.open(encoding="ascii", errors="replace") as log:
        check_debug(log, move=args.move_seq, x_edges=args.x_edges, y_edges=args.y_edges)
    with args.queue_status_jsonl.open(encoding="utf-8") as stream:
        check_queue((json.loads(line) for line in stream), args.move_seq)
    print("PG15 fault and queued-command retirement verified for this capture.")


if __name__ == "__main__":
    main()
