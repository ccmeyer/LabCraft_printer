"""Host observations only. Never infer device state from reconnects or files."""
from collections import deque
from hashlib import sha256
from itertools import islice
import time

from HostBlackBoxLog import utc_now_iso


def stamp():
    return {"utc": utc_now_iso(), "monotonic_ns": time.monotonic_ns()}


def reference(value):
    """Correlate experiment-specific identifiers without copying customer labels."""
    return sha256(str(value).encode("utf-8")).hexdigest()[:16] if value else None


class ConnectionEvidence:
    def __init__(self):
        self.current = {"generation": None, "number": 0}
        self.history = deque(maxlen=8)
        self.resets = deque(maxlen=8)
        self.requests = deque(maxlen=8)
        self.boot_count = None
        self.identity = {"app_version": None, "app_commit": None, "firmware": None}

    def begin(self, generation):
        if self.current["generation"] is not None:
            self.end("reader_replaced")
            self.history.append(self.current)
        self.current = {"generation": generation, "number": self.current["number"] + 1, "start": stamp()}

    def end(self, reason):
        if "end" not in self.current:
            self.current.update(end=stamp(), end_reason=reason)

    def requested(self, reason):
        self.requests.append({**stamp(), "generation": self.current["generation"], "reason": reason})

    def observe(self, report):
        count = report.get("boot_count")
        prior = self.boot_count
        valid = type(count) is int and 0 < count <= 0xffffffff
        if valid and prior is not None and count > prior:
            evidence = "boot_counter_advanced"
        elif valid and prior is not None:
            evidence = "repeated_report" if count == prior else "older_or_discontinuous_counter"
        else:
            evidence = "startup_history" if prior is None else "counter_unavailable"
        if valid and (prior is None or count > prior):
            self.boot_count = count
        self.resets.append({
            **stamp(), "generation": self.current["generation"], "observation": evidence,
            "previous_boot_count": prior, "boot_count": count, "report": dict(report),
        })

    def describe(self, reason):
        reset = reason == "reset_report" and bool(self.resets)
        history = list(self.resets)
        current = history.pop() if reset else None
        return {
            "kind": reason, "captured": stamp(), "connection": dict(self.current),
            "previous_connections": list(self.history), "identity": dict(self.identity),
            "reset_observation": current, "historical_reset_reports": history,
            "reset_requests": list(self.requests),
            "boot_counter_advanced": bool(current and current["observation"] == "boot_counter_advanced"),
            "history_possibly_truncated": any(len(q) == q.maxlen for q in (
                self.history, self.requests, self.resets)),
        }


def execution_evidence(machine):
    """Read the active binding in memory, before the disconnect clears the queue."""
    command = getattr(machine, "_pending_dispense", None)
    details = {"pending": command is not None, "plan": None, "revision": None,
               "calibration_ref": None, "receipt": None}
    kw = getattr(command, "kwargs", None) or {}
    sid = kw.get("stock_id")
    if command is not None:
        receipt = getattr(command, "dispense_result", None)
        conflict = getattr(command, "dispense_conflict", None)
        if conflict and receipt:
            details["conflicting_receipts"] = [receipt.to_dict(), conflict.to_dict()]
            receipt = None
        details.update(
            command_number=command.command_number, requested=command.param1,
            intent_ref=reference(kw.get("execution_intent_id")), well_ref=reference(kw.get("well_id")),
            stock_ref=reference(sid), receipt=receipt.to_dict() if receipt else None,
            receipt_save_failed=bool(getattr(command, "dispense_save_failed", False)),
        )
    # A missing experiment binding must not discard a verified pulse receipt.
    try:
        selected = getattr(machine.model, "experiment_model", None)
        plan = selected.get_execution_plan_snapshot() if selected is not None else None
        if plan:
            details.update(plan=reference(plan.plan_id), revision=plan.plan_revision)
            if sid:
                stock = next((s for s in plan.stocks if s.stock_id == sid), None)
                if stock:
                    details.update(head_ref=reference(stock.printer_head_id),
                                   calibration_ref=reference(stock.calibration_record_key))
    except Exception as exc:
        details["plan_error"] = type(exc).__name__
    return details


def bounded_tail(items, limit):
    return list(reversed(list(islice(reversed(items), limit))))
