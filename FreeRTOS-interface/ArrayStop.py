"""Read-only decisions for Pause and Stop After Well.

The controller owns the run state, saved progress and all command writes.
An ordinary stop can advance past a rejected or retired well. Converting a
pause freezes one boundary, even if that well has already been credited.
"""


def positive_seq32(value):
    try:
        seq32 = int(value or 0)
    except (TypeError, ValueError):
        return None
    return seq32 if seq32 > 0 else None


def pause_action_state(array_state, context):
    context = context if isinstance(context, dict) else {}
    phase = context.get("soft_stop_phase")
    origin = context.get("soft_stop_origin")
    action = None
    if array_state == "running":
        action = "finish"
    elif array_state == "stop_requested":
        if phase == "paused_safe_stop_recovery":
            action = "retry"
        elif phase == "paused_finalization":
            action = "finalize"
        else:
            action = "continue"
    return {
        "array_active": array_state in {"running", "stop_requested"},
        "array_state": array_state,
        "safe_stop_action": action,
        "can_resume_entire_array": array_state == "running",
        "soft_stop_phase": phase,
        "soft_stop_origin": origin,
        "watermark_uncertain": (
            origin == "immediate_pause" and phase == "paused_safe_stop_recovery"
        ),
    }


def paused_barrier(array_state, context):
    """Choose the boundary once. A retry can only reuse the frozen sequence."""
    if array_state == "running":
        return positive_seq32(context.get("current_barrier_seq32") or context.get("paused_completed_seq32"))
    if context.get("soft_stop_origin") == "immediate_pause":
        return positive_seq32(context.get("soft_stop_frozen_barrier_seq32"))
    return positive_seq32(context.get("soft_stop_barrier_seq32") or context.get("current_barrier_seq32"))


def next_barrier(queued_wells, *, rejected, last_retired):
    """Return the first eligible dispense in queue order for an ordinary stop."""
    for well in queued_wells:
        if isinstance(well, dict):
            seq = positive_seq32(well.get("dispense_seq32"))
            if seq is not None and seq not in rejected and seq > last_retired:
                return seq
    return None


def waiting_for_credits(context, queued_wells):
    """Later lookahead may be cleared once all wells through the frozen boundary settle."""
    if context.get("soft_stop_origin") != "immediate_pause":
        return bool(queued_wells)
    barrier = positive_seq32(context.get("soft_stop_frozen_barrier_seq32"))
    if barrier is None:
        return False
    for well in queued_wells:
        if isinstance(well, dict):
            seq = positive_seq32(well.get("dispense_seq32"))
            if seq is not None and seq <= barrier:
                return True
    return False


def cleared_intent_ids(context):
    """Only intents beyond the confirmed stop can be discarded after queue clear."""
    barrier = positive_seq32(context.get("soft_stop_barrier_seq32"))
    cleared = []
    if barrier is not None:
        for well in list(context.get("queued_wells") or []):
            seq = positive_seq32(well.get("dispense_seq32"))
            intent = well.get("execution_intent_id")
            if seq is not None and seq > barrier and intent:
                cleared.append(intent)
    return cleared
