"""One owner for a rack route. The marker means possession or clearance is unverified."""

import json
import os
from pathlib import Path
import uuid


class RackHold:
    """Create exclusively before any write to the controller. Never guess a data root."""

    def __init__(self, paths, *, simulation=False):
        root = getattr(paths, "metadata_root", None)
        self.simulation = simulation
        self.path = None if simulation or not root else Path(root) / "rack-transfer.pending"
        self.token = None
        if self.path:
            try:
                self.token = self.path.read_bytes()
            except FileNotFoundError:
                pass
            except OSError:
                self.token = b""  # unreadable also means blocked

    def _sync_directory(self):
        if os.name == "posix":
            fd = os.open(self.path.parent, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)

    def reserve(self, slot, head, session):
        if self.token is not None:
            raise ValueError("A previous transfer requires review.")
        identity = getattr(head, "printer_head_id", None) or head.get_stock_id()
        data = json.dumps(dict(id=uuid.uuid4().hex, slot=slot + 1, session=session,
                               head=str(identity))).encode()
        if self.simulation:
            self.token = data
            return
        if not self.path or not self.path.is_absolute():
            raise ValueError("Machine-specific rack recovery storage is unavailable.")
        try:
            with self.path.open("xb") as f:
                f.write(data)
                f.flush()
                os.fsync(f.fileno())
            self._sync_directory()
        except OSError:
            self.token = b""
            raise
        self.token = data

    def release(self, token):
        if not token or token != self.token:
            raise ValueError("Cannot verify the rack recovery record.")
        if not self.simulation:
            if self.path.read_bytes() != token:
                raise ValueError("Rack recovery record changed.")
            self.path.unlink()
            self._sync_directory()
        self.token = None


class RackTransfer:
    """Build the entire route privately. Only publish it if every prerequisite passed."""

    def __init__(self, controller, slot, returning, sequence):
        self.controller = controller
        self.machine = controller.machine
        self.rack = controller.model.rack_model
        self.slot = slot
        self.source = self.rack.slots[slot]
        self.location = dict(self.source.coordinates or {})
        self.returning = returning
        self.sequence = sequence
        self.loaded = returning
        self.head = self.rack.gripper_printer_head if returning else self.rack.slots[slot].printer_head
        self.head_id = getattr(self.head, "printer_head_id", None)
        self.session = getattr(self.machine, "_regulator_session", None)
        self.epoch = controller.model.machine_model.get_motion_trust_epoch()
        self.simulation = controller._rack_storage().simulation
        self.owner = {} if self.simulation else {"_rack_owner": self}
        self.queue = self.machine.command_queue
        self.start = self.queue.command_number
        self.staged = self.queue if self.simulation else type(self.queue)()
        self.staged.command_number = self.start
        self.commands = ()
        self.completed = 0
        self.prompt = None
        self.deferred = None
        self.building = True
        self.published = False
        self.failed = False
        self.origin = (dict(controller.expected_position), controller.expected_location,
                       getattr(controller, "_pending_motion_endpoint_evidence", None))
        self.token = None

    def valid(self):
        m = self.machine
        mm = self.controller.model.machine_model
        if (m._rack_transfer is not self or self.failed
                or getattr(m, "_regulator_session", None) != self.session
                or self.controller.model.rack_model is not self.rack
                or self.slot >= len(self.rack.slots) or self.rack.slots[self.slot] is not self.source
                or self.source.coordinates != self.location
                or not mm.is_connected() or not mm.motors_are_enabled() or not mm.motors_are_homed()
                or mm.get_motion_trust_epoch() != self.epoch
                or self.controller.get_queue_clear_state()["state"] != "idle"
                or not self.simulation and (not m._transport_ready or m._disconnect_in_progress
                    or m._pending_clear_request or m._clear_unconfirmed or m.regulator_motion_fault
                    or m._command_queue_blocked_reason or m._transport_fault_report
                    or m.get_xy_motion_recovery_state() != "idle")):
            return False
        slot = self.rack.slots[self.slot]
        return (getattr(self.head, "printer_head_id", None) == self.head_id
                and slot.printer_head is (None if self.loaded else self.head)
                and self.rack.gripper_printer_head is (self.head if self.loaded else None)
                and self.rack.gripper_slot_number == (self.slot if self.loaded else None)
                # A manually inserted calibration chip can return to an
                # unconfirmed slot. It must still be confirmed before pickup.
                and (slot.locked if self.loaded else (self.returning or slot.confirmed) and not slot.locked))

    def require(self, accepted, step):
        if not accepted or not self.valid():
            raise ValueError(f"Rack transfer stopped at {step}.")

    def leg(self, returning):
        c = self.controller
        plan = self.rack.plan_transfer_from_gripper if returning else self.rack.plan_transfer_to_gripper
        ok, reason = plan(self.slot)
        self.require(ok, reason)
        coords = self.rack.get_slot_coordinates(self.slot)
        self.require(coords and coords == self.location, "missing or changed slot coordinates")
        name = f"Slot-{self.slot + 1}"
        if not returning:
            self.require(c.open_gripper(**self.owner), "opening before pickup")
        self.require(c.move_to_location(name, x_offset=3000 if returning else 9000,
                                        coords=coords, **self.owner), "approach")
        direct = dict(coords=coords, override=True, ignore_safe_height=True, **self.owner)
        self.require(c.move_to_location(name, **direct), "seating")
        grip = c.open_gripper if returning else c.close_gripper
        self.require(grip(handler=lambda: self.handoff(returning), **self.owner), "gripper handoff")
        self.require(c.move_to_location(name, x_offset=9000 if returning else 3000,
                                        **direct), "withdrawal")
        if returning:
            self.require(c.close_gripper(**self.owner), "closing after withdrawal")

    def launch(self):
        c, m = self.controller, self.machine
        m._rack_transfer = self
        if self.simulation:
            m.set_sequence_pause(True)
        try:
            self.leg(self.returning)
            if self.sequence:
                self.require(c.move_to_location("camera", **self.owner), "imager movement")
                self.leg(True)
            self.target = dict(c.expected_position)
            self.commands = tuple(self.staged.queue)
            self.require(self.commands and not self.failed, "command preparation")
            if not self.simulation:
                mm = c.model.machine_model
                self.require(not self.queue.queue and self.queue.command_number == self.start
                             and m.rack_idle() and not mm.paused and not mm.transport_paused
                             and not mm.is_busy() and mm.get_current_position_dict_capital() == self.origin[0],
                             "queue and position verification")
            self.building = False
            for cmd in self.commands:
                self.bind(cmd)
            storage = c._rack_storage()
            storage.reserve(self.slot, self.head, self.session)
            self.token = storage.token
            self.published = True
            if not self.simulation:
                self.queue.queue.extend(self.commands)
                self.queue.command_number = self.staged.command_number
                self.queue._empty_completion_emitted = False
                for cmd in self.commands:
                    self.queue._emit_command_event(cmd, "queued")
            m.set_sequence_pause(False)
            m.send_next_command()
        except Exception as exc:
            self.abort(str(exc), stop=True)
        return not self.failed

    def bind(self, cmd):
        handler = cmd.handler
        # Bind the actual command object, including location updates and gripper signals.
        def complete(**kwargs):
            if self.failed or self.machine._rack_transfer is not self or self.completed >= len(self.commands):
                return
            if self.commands[self.completed] is not cmd or cmd.status != "Completed":
                return
            if not self.valid() or (not self.simulation and not cmd.send_attempts):
                self.abort("Transfer identity or command evidence changed.", stop=True)
                return
            if self.prompt is cmd:
                self.deferred = lambda: complete(**kwargs)
                return
            self.completed += 1
            if handler:
                try:
                    handler(**kwargs)
                except Exception as exc:
                    self.abort(f"Rack completion failed: {exc}", stop=True)

        cmd.handler = complete

    def handoff(self, returning):
        if self.loaded != returning or not self.valid():
            raise ValueError("Unexpected rack handoff.")
        self.loaded = not returning
        if returning:
            self.rack.transfer_from_gripper(self.slot)
        else:
            self.rack.transfer_to_gripper(self.slot)
        self.require(True, "inventory confirmation")

    def confirm(self, cmd, accepted):
        if self.failed or cmd is not self.prompt or self.machine._rack_transfer is not self:
            return
        if not accepted or not self.valid() or self.machine._operator_pause:
            self.abort("Gripper confirmation interrupted.", stop=True)
            return
        self.prompt = None
        if self.deferred:
            deferred, self.deferred = self.deferred, None
            deferred()
        if self.valid():
            self.machine.confirm_gripper_ready()

    def observe(self):
        if self.failed or not self.published:
            return
        if not self.valid() or any(cmd.status == "Canceled" for cmd in self.commands):
            self.abort("Transfer interrupted or inventory changed.", stop=True)
            return
        if self.queue.queue or self.prompt is not None:
            return
        if self.completed != len(self.commands) or self.loaded != (not self.returning and not self.sequence):
            self.abort("Missing rack command completion.", stop=True)
            return
        c = self.controller
        if not self.simulation:
            if not self.machine.rack_idle():
                return
            state = c._advance_position_reconciliation().get("state")
            if state == "pending":
                return
            if state in ("mismatch", "trust_changed", "timed_out") or (
                    c.model.machine_model.get_current_position_dict_capital() != self.target):
                self.abort("Withdrawal position was not verified.")
                return
        try:
            c._rack_storage().release(self.token)
        except (OSError, ValueError) as exc:
            self.abort(str(exc))
            return
        self.machine._rack_transfer = None
        if self.sequence:
            c._finish_sequence()

    def abort(self, reason, *, stop=False):
        if self.failed or self.machine._rack_transfer is not self:
            return
        self.failed = True
        c, m = self.controller, self.machine
        m._rack_transfer = None
        if self.published:
            # Also fence requeued commands and stale callbacks across ACKs and Resume.
            for cmd in self.commands:
                cmd.rack_aborted = True
                cmd.handler = None
            if not self.simulation:
                m._cancel_all_queue_ack_waits()
                m._clear_queue_gap_repair("rack_transfer_aborted")
                # Only a confirmed Clear may realign the counter. Keep any
                # possibly transmitted prefix for ACK and recovery accounting.
                while (self.queue.queue and self.queue.queue[-1] in self.commands
                       and not getattr(self.queue.queue[-1], "rack_attempted", False)):
                    self.queue.queue.pop()
        else:
            if self.simulation:
                self.queue.queue.clear()
                self.queue.command_number = self.start
            if self.session == getattr(m, "_regulator_session", None):
                c.expected_position, c.expected_location, c._pending_motion_endpoint_evidence = self.origin
        # Withdraw the speculative plan. The displayed inventory remains the
        # last committed handoff and is blocked by the independent hold.
        self.rack.sync_expected_to_actual()
        m._rack_blocked = c.rack_recovery_required()
        if self.published and stop:
            c._stop_rack_prefix(self)
        if self.simulation:
            m.set_sequence_pause(False)
        if m._rack_blocked:
            reason += " Use Review Rack before moving or printing."
            c._emit_optional("rack_transfer_changed")
        if self.sequence:
            c._abort_sequence(reason)
        elif stop or not self.published:
            # Clear and disconnect run inside the transport. Never delay either
            # behind a modal error. The rack itself retains the review warning.
            c.error_occurred_signal.emit("Head Transfer Blocked", reason)
