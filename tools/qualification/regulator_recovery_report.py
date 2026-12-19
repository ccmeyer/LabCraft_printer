"""Replay LC-001's single authorized retained-limit recovery without importing Qt."""

from tools import service_motion
from .app_mcu_report import STATUS_FIELDS


SUITE = "retained_print_limit_v1"
GATES = ("regulator-clear", "regulator-home")
FIELDS = (*STATUS_FIELDS, "Pause_after_seq32", "Regulator_motion")


def require_status(event, session, fault, state, receipt=0, attempt=0):
    # Deliberately narrower than ordinary app recovery. No queued, completed
    # or interrupted work in this session. Only the previous print diagnostic.
    motion = event.get("Regulator_motion")
    if (not session or not fault or event.get("kind") != "status"
            or any(event.get(k) != int(k == "Transport_paused" and state != 0)
                   for k in FIELDS[:-1])
            or motion != dict(state=state, session=session, fault_id=fault, regulator="print",
                              phase="pressure regulation", failure_reason="an unexpected limit was detected",
                              current_session=False, opcode=0xFA, failed_command_number=1, last_completed=0,
                              clear_seq=receipt, attempt=attempt)):
        raise ValueError("Missing the expected retained print limit or empty session evidence")


def analyze(events):
    controls = [e for e in events if e["kind"] != "status"]
    expected = ["tx_HELLO", "HELLO_ACK", GATES[0], "tx_CLEAR", "CLEAR_ACK", "clear_status_confirmed",
                GATES[1], "tx_REHOME", "verified", "tx_GOODBYE", "BYE_ACK", "BYE_DONE"]
    if [e["kind"] for e in controls] != expected:
        raise ValueError("Incomplete or repeated recovery controls")
    hello, ack, clear_gate, clear, cleared, confirmed, home_gate, home, verified, bye, bye_ack, done = controls
    if (hello["seq"] != ack["seq"] or clear["seq"] != cleared["seq"] or clear["seq"] != confirmed["seq"]
            or not bye["seq"] == bye_ack["seq"] == done["seq"]
            or clear["session"] != hello["session"] or home["session"] != hello["session"]
            or len({e["seq"] for e in (hello, clear, home, bye)}) != 4):
        raise ValueError("Unmatched recovery control sequences")
    session, fault = hello["session"], clear_gate["fault"]
    statuses = [e for e in events if e["kind"] == "status"]
    if len({e["generation"] for e in statuses}) != 1:
        raise ValueError("Reader changed during regulator recovery")
    if not any(e["rx"] == confirmed["rx"] and "cmd_depth" in e
               for e in events[events.index(cleared) + 1:events.index(confirmed)]):
        raise ValueError("Queue clear lacks a matching status after the acknowledgment")
    for marker, state, receipt, attempt, after in (
            (clear_gate, 1, 0, 0, ack), (home_gate, 2, clear["seq"], 0, confirmed),
            (verified, 0, clear["seq"], home["seq"], home)):
        prior = [e for e in events[:events.index(marker)] if e["kind"] == "status" and "cmd_depth" in e]
        if not prior or events.index(prior[-1]) <= events.index(after):
            raise ValueError("Missing fresh status for recovery step")
        require_status(prior[-1], session, fault, state, receipt, attempt)
    if home_gate["fault"] != fault:
        raise ValueError("Fault changed between confirmations")
    return [{"name": SUITE, "pass": True, "details": dict(fault=fault, session=session,
                                                         clear=clear["seq"], home=home["seq"])}]


def verify_gates(db, session, run, events):
    for stage in GATES:
        observed = [e["receipt"] for e in events if e["kind"] == stage]
        actual = service_motion.gate_receipt(db, session, stage)
        if observed != [actual] or not service_motion.validates_receipt(actual, stage, session, run):
            raise ValueError("Missing physical confirmation for " + stage)
