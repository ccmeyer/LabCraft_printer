"""Evaluate the ordered app/UART evidence independently of the app under test."""

import json

RECONNECT = "app_reconnect_queued_wait"
CLEAR = "app_clear_confirmation"
SUITE = "app_mcu_transport_v1"
STATUS_FIELDS = ("cmd_depth", "Current_command", "Last_completed", "Last_accepted",
                 "Last_retired", "Transport_paused", "Pause_watermark_reached")


def evidence_bytes(observed):
    return (json.dumps(observed, sort_keys=True, indent=2, allow_nan=False) + "\n").encode("utf-8")


def _counter(value):
    return type(value) is int and 0 <= value <= 0xffffffff


def healthy(frame):
    return (all(_counter(frame.get(k)) for k in STATUS_FIELDS[:5])
            and all(type(frame.get(k)) in (bool, int) and frame[k] == 0 for k in STATUS_FIELDS[5:]))


def empty(frame):
    retired = frame.get("Last_retired", frame.get("Last_completed"))
    return (_counter(frame.get("cmd_depth")) and frame["cmd_depth"] == 0
            and type(frame.get("Transport_paused")) in (bool, int) and frame["Transport_paused"] == 0
            and _counter(retired) and _counter(frame.get("Current_command"))
            and retired == frame["Current_command"])


def _one(events, kind):
    rows = [(i, e) for i, e in enumerate(events) if e["kind"] == kind]
    if len(rows) != 1:
        raise ValueError(f"Expected one {kind}, observed {len(rows)}")
    return rows[0]


def _handshake(events, tx_kind, ack_kind):
    write, tx = _one(events, tx_kind)
    ack, rx = _one(events, ack_kind)
    if write >= ack or not _counter(tx["seq"]) or rx["seq"] != tx["seq"]:
        raise ValueError(f"Unmatched {ack_kind}")
    return ack


def reconnect(events):
    hello = _handshake(events, "tx_HELLO", "HELLO_ACK")
    queued, _ = _one(events, "queue_wait")
    tx, wait = _one(events, "tx_WAIT")
    done, retired = _one(events, "wait_retired")
    ready = next((i for i, e in enumerate(events) if i > hello and e["kind"] == "status" and healthy(e)), None)
    witnessed_retirement = any(e["kind"] == "status" and e.get("Last_retired") == wait["seq"]
                               for e in events[tx + 1:done])
    if (ready is None or not hello < queued < ready < tx < done
            or wait["seq"] != retired["seq"] or not witnessed_retirement):
        raise ValueError("WAIT dispatch or retirement lacks its ordered MCU witness")
    return {"first_healthy_rx": events[ready]["rx"], "wait_seq": wait["seq"],
            "partial_before_healthy": any(e["kind"] == "status" and "cmd_depth" not in e
                                          for e in events[queued + 1:ready])}


def clear(events):
    ack = _handshake(events, "tx_CLEAR", "CLEAR_ACK")
    confirmed, result = _one(events, "clear_status_confirmed")
    accepted, _ = _one(events, "controller_confirmed")
    # Confirmation must occur inside the actual status callback. A recent
    # healthy frame in another callback cannot corroborate this decision.
    if not ack < confirmed < accepted or result["seq"] != events[ack]["seq"]:
        raise ValueError("Unmatched CLEAR confirmation")
    frame = next((e for e in reversed(events[ack+1:confirmed]) if e["kind"] == "status"), None)
    if frame is None or not result.get("rx") or frame["rx"] != result["rx"] or not empty(frame):
        raise ValueError("CLEAR completed without a qualifying status frame")
    return {"confirming_rx": frame["rx"], "clear_seq": result["seq"],
            "partial_after_ack": any(e["kind"] == "status" and "cmd_depth" not in e
                                      for e in events[ack+1:confirmed])}


CASE_CHECKS = ((RECONNECT, reconnect), (CLEAR, clear))


def analyze(trace):
    """Evaluate events in app delivery order, using receive IDs from SerialReader."""
    rows = []
    for name, check in CASE_CHECKS:
        try:
            details = check([e for e in trace if e["case"] == name])
            rows.append({"name": name, "pass": True, "details": details})
        except (TypeError, KeyError, ValueError) as exc:
            rows.append({"name": name, "pass": False, "details": {"error": str(exc)}})
    return rows
