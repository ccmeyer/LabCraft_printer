"""Evidence for releasing an operator pause. No transport or Qt side effects."""

from dataclasses import dataclass
from typing import Callable


def regulator_queue_empty(data):
    # Only the depth-bearing chunk can prove that all accepted work has
    # been retired. Never combine fields across packets or connections.
    retired = data.get("Last_retired")
    completed = data.get("Last_completed")
    return (
        data.get("cmd_depth") == 0 and data.get("Pause_watermark_reached") == 0
        and data.get("Pause_after_seq32") == 0
        and type(retired) is int and type(completed) is int and 0 <= completed <= retired
        and retired == data.get("Current_command") == data.get("Last_accepted")
    )


@dataclass
class OperatorPause:
    """Local dispatch hold, independent of gripper and queue-recovery gates."""
    generation: str | None = None
    resume_ns: int | None = None
    drain_before_status: bool = False
    released_ns: int | None = None
    continue_array: Callable[[], None] | None = None
    tracked_well: tuple[int, str] | None = None
    depth_ns: int | None = None
    active_ns: int | None = None

    def reset_feedback(self):
        self.released_ns = self.depth_ns = self.active_ns = None

    def observe(self, data, *, received, now_ns, accepted, pending, verified):
        """Collect evidence across receipt settlement, only after Resume and drain."""
        if self.resume_ns is None or self.drain_before_status:
            return
        if (type(received) is not int or not self.resume_ns < received <= now_ns
                or data.get("Transport_paused") != 0 or data.get("Pause_watermark_reached") != 0
                or data.get("Last_accepted") != accepted):
            self.reset_feedback()
            return
        # A terminal frame can arrive before the reader drains and credits
        # the paused well. Collect its evidence on either side of that credit.
        if pending or self.tracked_well:
            cmd = pending or verified
            if not cmd or not self._observe_resumed_well(cmd, data, received):
                self.reset_feedback()
                return
        elif self.continue_array and verified:
            seq = verified.command_number
            if any(type(data.get(k)) is not int or data[k] < seq
                   for k in ("Current_command", "Last_completed", "Last_retired")):
                self.reset_feedback()
                return
        self.released_ns = received

    def _observe_resumed_well(self, cmd, data, received):
        """Both alternating reports must independently describe the same retired dispense."""
        if (self.generation is None or data.get("__host_rx_generation") != self.generation
                or cmd.dispense_reader_generation != self.generation
                or data.get("Pause_after_seq32") != 0
                or (self.released_ns is not None and received < self.released_ns)
                or any(type(data.get(k)) is not int or data[k] != cmd.command_number
                       for k in ("Current_command", "Last_completed", "Last_retired", "Last_accepted"))):
            return False
        if "cmd_depth" in data:
            if not regulator_queue_empty(data) or "print_active" in data or "refuel_active" in data:
                return False
            self.depth_ns = received
        else:
            if (not all(type(data.get(k)) is int for k in "XYZ")
                    or data.get("print_active") != 1 or data.get("refuel_active") != 1):
                return False
            self.active_ns = received
        return True

    def feedback_is_current(self, state, *, now_ns, timeout_ms):
        """The older report limits the pair. A later reader rejection invalidates it."""
        proof = self.released_ns
        if self.tracked_well:
            if (not state or state["generation"] != self.generation
                    or self.depth_ns is None or self.active_ns is None):
                return False
            proof = min(self.depth_ns, self.active_ns)
        return (proof is not None and 0 <= now_ns - proof < timeout_ms * 1_000_000
                and (not state or (state["last_rejection_ns"] or 0) < proof))
