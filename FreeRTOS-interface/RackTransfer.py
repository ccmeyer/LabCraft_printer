"""One owner for a rack route. The marker means possession or clearance is unverified."""

import json
import os
from pathlib import Path
import stat
import uuid

from MotionPositionContract import XYZ_HOME_POSITION


class RackHold:
    """Create exclusively before any write to the controller. Never guess a data root."""

    def __init__(self, paths, *, simulation=False):
        root = getattr(paths, "metadata_root", None)
        self.simulation = simulation
        self.path = None if simulation or not root else Path(root) / "rack-transfer.pending"
        self.token = self._read() if self.path else None
        # The disk record proves only that a physical transfer may have begun.
        # Never reconstruct the contents of the gripper from it.
        self.live_load = None

    def _read(self):
        try:
            info = self.path.lstat()
        except FileNotFoundError:
            return None
        except OSError:
            return b""
        if not stat.S_ISREG(info.st_mode):
            return b""
        try:
            return self.path.read_bytes()
        except OSError:
            return b""  # A record seen but not readable must still block.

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
        # Never expose an empty or torn marker on a pre-transmission failure.
        # A complete final name is the only record that can authorize sending.
        stage = self.path.with_name(f".rack-transfer-{uuid.uuid4().hex}.tmp")
        created = False
        try:
            with stage.open("xb") as f:
                created = True
                if f.write(data) != len(data):
                    raise OSError("Incomplete rack record.")
                f.flush()
                os.fsync(f.fileno())
            if os.name == "nt":
                stage.rename(self.path)  # Windows rename refuses an existing target
                created = False
            else:
                os.link(stage, self.path)  # POSIX rename would overwrite
                stage.unlink()
                created = False
            self._sync_directory()
        except OSError:
            # A competing record or a failed directory sync still requires
            # review. If no final name exists, this route was never published.
            self.token = self._read()
            raise
        finally:
            if created:
                try:
                    stage.unlink()
                except OSError:
                    pass  # Never delete or replace another writer's final record.
        self.token = data

    def verify(self, token):
        if not token or token != self.token:
            raise ValueError("Cannot verify the rack record. Check storage and restart the app. "
                             "If still blocked, preserve the machine folder and contact support.")
        if not self.simulation and self._read() != token:
            raise ValueError("Rack recovery record changed.")

    def release(self, token):
        self.verify(token)
        if not self.simulation:
            self.path.unlink()
            self._sync_directory()
        self.token = None
        self.live_load = None


class LiveRackLoad:
    """Keep the original assignment only while the actual transfer context survives."""

    def __init__(self, transfer, token):
        self.token = token
        self.machine = transfer.machine
        self.session = transfer.session
        self.rack = transfer.rack
        self.slot = transfer.source
        self.head = transfer.head
        self.stock = self.head.stock_solution
        self.stock_id = self.head.get_stock_id()
        self.volume = self.head.current_volume
        self.experiment = transfer.controller.model.experiment_model
        self.plan = self.experiment.get_execution_plan_snapshot()

    def matches(self, review):
        return (self.token == review.token and self.machine is review.machine
                and self.session == getattr(review.machine, "_regulator_session", None)
                and self.rack is review.rack and self.slot is review.source
                and self.experiment is review.controller.model.experiment_model
                and self.plan is self.experiment.get_execution_plan_snapshot()
                and self.head is review.head and self.stock is self.head.stock_solution
                and self.stock_id == self.head.get_stock_id() and self.volume == self.head.current_volume)


class RackReview:
    """One inspection, bound to an unchanged idle connection. Never reload consent."""

    def __init__(self, controller, *, return_only=False):
        self.controller = controller
        self.return_only = return_only
        self.hold = controller._rack_storage()
        self.token = self.hold.token
        self.hold.verify(self.token)
        try:
            record = json.loads(self.token)
        except ValueError as exc:
            raise ValueError("Unreadable rack record. Preserve the machine folder and contact support.") from exc
        self.rack = controller.model.rack_model
        if (not isinstance(record, dict) or type(record.get("slot")) is not int
                or not 1 <= record["slot"] <= len(self.rack.slots)
                or not isinstance(record.get("head"), str) or not record["head"].strip()
                or not isinstance(record.get("id"), str) or not record["id"]):
            raise ValueError("Unreadable rack record. Preserve the machine folder and contact support.")
        self.slot = record["slot"] - 1
        self.identity = record["head"]
        self.source = self.rack.slots[self.slot]
        self.machine = controller.machine
        self.head = self._inventory()
        self.stock_id = self.head.get_stock_id() if self.head is not None else None
        self.loaded = False
        self.boundary = self._boundary()

    def _inventory(self):
        r = self.rack
        head = r.gripper_printer_head
        if head is not None:
            if r.gripper_slot_number != self.slot or self.source.printer_head is not None:
                raise ValueError("Loaded head and original slot disagree.")
        else:
            head = self.source.printer_head
        if head is not None and str(head.printer_head_id or head.get_stock_id()) != self.identity:
            raise ValueError("Head identity changed. Check the original slot and contact support.")
        return head

    def _boundary(self):
        m = self.machine
        return (getattr(m, "_regulator_session", None), m.command_queue.command_number,
                getattr(m, "_rack_interruption", 0), self.controller.model.machine_model.get_motion_trust_epoch(),
                self.rack.gripper_printer_head, self.rack.gripper_slot_number,
                self.source.printer_head, self.source.locked, dict(self.source.coordinates or {}))

    def conflicting_slots(self):
        numbers = []
        for number, slot in enumerate(self.rack.slots, start=1):
            other = slot.printer_head
            if slot is not self.source and other is not None and str(
                    other.printer_head_id or other.get_stock_id()) == self.identity:
                numbers.append(number)
        return numbers

    def can_preserve_load(self):
        live = self.hold.live_load
        return live is not None and live.matches(self) and not self.conflicting_slots()

    def same_inventory(self):
        try:
            return (self.controller.model.rack_model is self.rack and self.machine is self.controller.machine
                    and self.slot < len(self.rack.slots) and self.rack.slots[self.slot] is self.source
                    and (self.head is None or self.head.get_stock_id() == self.stock_id)
                    and self._inventory() is self.head and self.boundary[4:] == self._boundary()[4:])
        except ValueError:
            return False

    def check(self):
        c, m = self.controller, self.machine
        mm = c.model.machine_model
        self.hold.verify(self.token)
        if (not self.same_inventory() or self.boundary != self._boundary()
                or not c.rack_recovery_required() or not mm.is_connected()
                or mm.is_busy() or mm.paused or mm.transport_paused
                or c.get_queue_clear_state()["state"] != "idle" or not m.check_if_all_completed()
                or c.get_array_run_state() not in ("idle", "resume_ready")
                or getattr(c, "_soft_stop_clear_uncertain", False)
                or getattr(c, "_seq_state", "idle") != "idle"
                or c._plate_calibration_motion_is_blocked()
                or not self.hold.simulation and (
                    not m.rack_idle(review=True) or m._tx_paused or m._sequence_pause
                    or m.regulator_motion_fault or m.get_xy_motion_recovery_state() not in ("idle", "home_required")
                    or m._command_queue_blocked_reason not in (None, "xy_rehome_required"))):
            raise ValueError("Complete any required Clear or regulator recovery. Wait for an idle "
                             "connection, then review the rack again.")

    def inspect(self, confirm):
        self.check()
        choice = confirm(self.slot + 1, self.identity)
        if choice is not True and choice not in ("empty", "loaded"):
            return False
        self.check()
        self.loaded = choice == "loaded"
        mm = self.controller.model.machine_model
        if not mm.motors_are_enabled():
            raise ValueError("When safe to enable motors, do so and wait for idle. "
                             "Then confirm the rack and Home path again.")
        mm.reset_home_status()
        self.boundary = self._boundary()
        return True


class RackTransfer:
    """Build the entire route privately. Only publish it if every prerequisite passed."""

    homing = False

    def __init__(self, controller, slot, returning, sequence, *, review=None):
        self.controller = controller
        self.machine = controller.machine
        self.rack = controller.model.rack_model
        self.slot = slot
        self.source = self.rack.slots[slot]
        self.location = dict(self.source.coordinates or {})
        self.returning = returning
        self.review = review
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
        if self.review:
            # A restart may have no experiment loaded. Allow only the inspected
            # physical return, never create a replacement stock or inventory.
            return self.review.return_only and self.review.same_inventory() and self.returning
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
        if not self.review:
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

    def prepare(self):
        self.leg(self.returning)
        if self.sequence:
            self.require(self.controller.move_to_location("camera", **self.owner), "imager movement")
            self.leg(True)
        self.target = dict(self.controller.expected_position)

    def launch(self):
        c, m = self.controller, self.machine
        m._rack_transfer = self
        if self.simulation:
            m.set_sequence_pause(True)
        try:
            self.prepare()
            self.commands = tuple(self.staged.queue)
            self.require(self.commands and not self.failed, "command preparation")
            if not self.simulation:
                mm = c.model.machine_model
                if self.queue.queue or self.queue.command_number != self.start:
                    raise ValueError("The command queue changed while preparing the transfer.")
                reason = m.rack_idle_blocker(review=self.homing)
                if reason is not None:
                    raise ValueError(reason)
                self.require(not mm.paused and not mm.transport_paused and not mm.is_busy()
                             and (self.homing or mm.get_current_position_dict_capital() == self.origin[0]),
                             "queue and position verification")
            self.building = False
            for cmd in self.commands:
                self.bind(cmd)
            storage = c._rack_storage()
            if self.review:
                storage.verify(self.review.token)
            else:
                storage.reserve(self.slot, self.head, self.session)
                storage.live_load = LiveRackLoad(self, storage.token)
            self.token = storage.token
            self.published = True
            if not self.simulation:
                self.queue.queue.extend(self.commands)
                self.queue.command_number = self.staged.command_number
                self.queue._empty_completion_emitted = False
                if self.homing and self.xy_recovery:
                    m._xy_rehome_command_numbers = {cmd.command_number for cmd in self.commands}
                    m._set_xy_motion_recovery_state("home_in_progress")
                for cmd in self.commands:
                    self.queue._emit_command_event(cmd, "queued")
            # Pumping can open a synchronous gripper confirmation dialog.
            if not self.homing:
                c._emit_optional("rack_transfer_changed")
                if self.failed or m._rack_transfer is not self:
                    return False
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
        if self.review:
            return
        if returning:
            self.rack.transfer_from_gripper(self.slot)
        else:
            self.rack.transfer_to_gripper(self.slot)
        self.require(True, "inventory confirmation")

    def confirm(self, cmd, accepted):
        if self.failed or cmd is not self.prompt or self.machine._rack_transfer is not self:
            return
        if not accepted or not self.valid() or self.machine.operator_pause_held:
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
        if self.completed != len(self.commands) or (not self.homing and
                self.loaded != (not self.returning and not self.sequence)):
            self.abort("Missing rack command completion.", stop=True)
            return
        c = self.controller
        if not self.simulation:
            if not self.machine.rack_idle(review=self.homing):
                return
            state = c._advance_position_reconciliation().get("state")
            if state == "pending":
                return
            if state in ("mismatch", "trust_changed", "timed_out") or (
                    c.model.machine_model.get_current_position_dict_capital() != self.target):
                self.abort("Withdrawal position was not verified.")
                return
        try:
            self.finish()
        except (OSError, ValueError) as exc:
            self.abort(str(exc))
            return
        self.machine._rack_transfer = None
        # The gripper callback precedes withdrawal. Only record this leg after
        # idle, endpoint reconciliation and release of the persistent hold.
        if not self.simulation:
            guard = getattr(self.machine, "_pickup_guard", None)
            if guard and guard.route is self:
                guard.settled.append("unload" if self.returning else "load")
        if self.review:
            self.machine._rack_blocked = c.rack_recovery_required()
        if self.sequence:
            c._finish_sequence()
        c._emit_optional("rack_transfer_changed")

    def finish(self):
        if self.review:
            # The operator returned the physical head. Any reconstructed
            # assignment (even one in a different slot) still needs review.
            self.rack.reconcile_rack_transfer(self.slot, loaded=False)
            if self.failed or self.machine._rack_transfer is not self:
                raise ValueError("Return interrupted during inventory review.")
        self.controller._rack_storage().release(self.token)

    def abort(self, reason, *, stop=False):
        if self.failed or self.machine._rack_transfer is not self:
            return
        self.failed = True
        c, m = self.controller, self.machine
        if self.homing and self.xy_recovery and m.get_xy_motion_recovery_state() == "home_in_progress":
            m._set_xy_motion_recovery_state("home_required")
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
        elif not self.published and not self.homing:
            c._refuse_head_transfer(self.slot, self.returning, reason)
        elif stop or not self.published:
            # Clear and disconnect run inside the transport. Never delay either
            # behind a modal error. The rack itself retains the review warning.
            c.error_occurred_signal.emit("Head Transfer Blocked", reason)


class RackHome(RackTransfer):
    """Reuse route staging, ownership and cancellation for one inspected Home."""

    homing = True
    steps = ("HOME_Z", "HOME_XY", "HOME_PR_BOTH")

    def __init__(self, controller, review):
        super().__init__(controller, review.slot, False, False, review=review)
        self.xy_recovery = not self.simulation and self.machine.get_xy_motion_recovery_state() == "home_required"

    def valid(self):
        m, c = self.machine, self.controller
        mm = c.model.machine_model
        if (m._rack_transfer is not self or self.failed or not self.review.same_inventory()
                or not mm.is_connected() or not mm.motors_are_enabled()
                or c.get_queue_clear_state()["state"] != "idle"):
            return False
        if self.simulation:
            return True
        xy = ("home_required", "home_in_progress") if self.xy_recovery else ("idle",)
        return (m._regulator_session == self.session and mm.get_motion_trust_epoch() == self.epoch
                and m._transport_ready and not m._disconnect_in_progress and not m._clear_unconfirmed
                and not m._pending_clear_request and not m.regulator_motion_fault and not m._transport_fault_report
                and m.get_xy_motion_recovery_state() in xy and (self.xy_recovery or not m._command_queue_blocked_reason))

    def prepare(self):
        m = self.machine
        self.target = dict.fromkeys("XYZ", XYZ_HOME_POSITION)
        if self.simulation:
            self.require(m.home_motors(), "simulated Home")
        else:
            m.homed, m.location = False, "Unknown"
            for step in self.steps:
                self.require(m.add_command_to_queue(step, 10000, 1000, 1000,
                                                     kwargs=self.owner), step)
        self.require(tuple(cmd.command_type for cmd in self.staged.queue) == self.steps, "full Home")
        self.controller.expected_position = dict(self.target)
        self.controller._pending_motion_endpoint_evidence = None

    def finish(self):
        c, m, review = self.controller, self.machine, self.review
        storage = c._rack_storage()
        storage.verify(self.token)
        # Physical clearance establishes permission to Home only. A reconstructed
        # object with matching ID cannot establish stock, volume or experiment.
        needs_return = review.loaded and not review.can_preserve_load()
        if needs_return:
            storage.live_load = None
            for slot in self.rack.slots:
                slot.unconfirm()
        else:
            self.rack.reconcile_rack_transfer(self.slot, loaded=review.loaded)
            if self.failed or m._rack_transfer is not self:
                raise ValueError("Home interrupted during inventory review.")
            storage.release(self.token)
        if not self.simulation:
            if self.xy_recovery:
                m._complete_xy_rehome()
            else:
                m.home_motor_handler()
        if needs_return:
            c._rack_return_review = RackReview(c, return_only=True)
