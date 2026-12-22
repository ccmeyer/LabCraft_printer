"""Synthetic R observations for a single deliberate EXIT. No new wire fields."""

from tools.qualification.hil.dry_exit import SOURCE

# Times are offsets from the simulated queue ACK. No physical speed is inferred.
SWITCH, OPEN, ARM, END, CLOSE, COMMIT = 540, 555, 560, 2550, 2560, 3560


def exit_reply(board, saved, *, stop=None):
    """Use the real status encoder while the one EXIT remains pending.

    stop is an offline test injection (time in ms, delivered cause). Only an
    already armed vented move can finish and close under ordinary Pause.
    """
    if stop and (stop[0] not in range(0, COMMIT + 1, 5) or
                 stop[1] not in ("pause", "clear", "goodbye", "fault", "session", "abort")):
        raise ValueError("Invalid synthetic interruption")
    identity = dict(source=SOURCE, session=board.session, reader=board.trace.events[-1]["generation"],
                    origin="restore_close", seq=board.seq, saved=saved, request_fence=0)
    record = dict(identity=identity, samples=[], handoff={}, motion={}, outcome={})
    board.trace.exit_record = record
    slots, motion = record["samples"], record["motion"]
    reply = bytearray()
    board.executing = True
    board.target[1] = 1638
    history = [764] * 5
    cause = None
    start = board.pos[1]
    for t in range(0, COMMIT + 281, 5):
        if stop and t == stop[0]:
            cause = stop[1]
            if cause != "pause" or not ARM < t <= CLOSE:
                break
        if t and t % 10 == 0 and t <= COMMIT:
            raw = 764 + 874 * min(t, 500) // 500
            history = history[1:] + [raw]
            sample = dict(id=t // 10, start_ms=t - 1, end_ms=t, raw=raw, result="valid",
                          mode="vacuum" if t <= SWITCH else "normal")
            if t in (SWITCH-10, SWITCH, SWITCH+10, COMMIT):
                slots.append(sample)
            board.feedback = [board.target[0], sum(history) // 5]
        if t < SWITCH:
            board.pos[1] = start + 2000 * min(t, 500) // 500
        if t == SWITCH:
            record["handoff"].update(switch_ms=t, ramp_complete=True, consecutive_ready=True,
                                     latest_id=slots[-1]["id"], active_vacuum=True, vent_closed=True,
                                     permission=True, busy=False)
            board.active[1] = 0
        if t == OPEN:
            motion.update(open_ms=t, vent_open=True)
        if t == ARM:
            # This synthetic 20,000 to 500 reset has a 4,488 ms observation limit.
            motion.update(arm_ms=t, from_steps=board.pos[1], target=500, authorized=True,
                          rate_hz=40000, timeout_ms=4488,
                          requested=board.pos[1] - 500)
        if ARM <= t <= END:
            board.pos[1] = motion["from_steps"] - motion["requested"] * (t - ARM) // (END - ARM)
        if t == END:
            motion.update(terminal_ms=t, end=board.pos[1], live=board.pos[1], monitored=True,
                          reason="complete", idle=True, limit=False, emitted=motion["from_steps"] - board.pos[1])
        if t == CLOSE:
            motion.update(close_ms=t, close_fence=sample["id"], close_command=True, output_closed=True,
                          slices=0, settle_ticks=0)
            if cause:
                break
        if CLOSE < t <= COMMIT and (t - CLOSE) % 20 == 0:
            motion["slices"] += 1
            motion["settle_ticks"] += 20
        if t == COMMIT:
            motion["settle_uninterrupted"] = True
            board.target[1] = saved
            board.feedback = None
            board.active[1] = 1
            board.executing = False
            # The regulated position need not equal the reset endpoint.
            board.pos[1] = 500 + saved - 1638
            record["outcome"].update(decision_ms=t, phase="published", published=saved, retirements=1,
                                     latest_id=slots[-1]["id"], permission=True, busy=False,
                                     reject_delta=0, continuity_break=False, fault=None,
                                     fresh_home=False, stop=None)
        if t and t % 20 == 0:
            reply.extend(board.status(t % 40 == 0))
            board.frames += 1
    if cause:
        record["outcome"].update(decision_ms=t, phase="blocked", stop=cause, stop_ms=stop[0],
                                 published=None, retirements=0, fresh_home="arm_ms" in motion,
                                 fault=1 if cause == "fault" else None)
    return bytes(reply)
