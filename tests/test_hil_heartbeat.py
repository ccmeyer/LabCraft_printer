"""Timing boundaries for the embedded Pi worker, without a Pi or devices."""
import socket
from types import SimpleNamespace

import pytest

from test_hil_safe_pilot import firmware


@pytest.fixture
def worker():
    scope = {"__name__": "offline_heartbeat"}
    exec(firmware.REMOTE_FIRMWARE_ROUNDTRIP, scope)
    return scope


@pytest.mark.parametrize("elapsed,passed", [(2.857, True), (3.0, False), (3.6, False)])
def test_queued_bytes_only_renew_before_deadline(worker, elapsed, passed):
    clock = [0.0]
    def ready(readers, writers, errors, timeout):
        assert timeout == 3
        clock[0] = elapsed
        return readers, [], []
    worker.update(time=SimpleNamespace(monotonic=lambda: clock[0]), select=SimpleNamespace(select=ready),
                  os=SimpleNamespace(read=lambda *_: b"....."),
                  threading=SimpleNamespace(Thread=lambda **_: SimpleNamespace(start=lambda: None)))
    evidence = {}
    if passed:
        worker["watch_attendance"]("root", "test", 1, evidence=evidence)
    else:
        with pytest.raises(RuntimeError, match="timeout"):
            worker["watch_attendance"]("root", "test", 1, evidence=evidence)
    assert evidence["heartbeat_bytes"] == (5 if passed else 0)
    assert evidence["gaps"][0]["bytes_read"] == 5
    assert evidence["gaps"][0]["outcome"] == ("heartbeat" if passed else "timeout")


@pytest.mark.parametrize("delay", [2.8, 3.0, 3.5])
def test_pause_before_select_does_not_restart_deadline(worker, delay):
    clock = iter([0, delay, 3 + max(0, delay-3)])
    waits = []
    def empty(readers, writers, errors, timeout):
        waits.append(timeout)
        return [], [], []
    worker.update(time=SimpleNamespace(monotonic=lambda: next(clock)), select=SimpleNamespace(select=empty))
    with pytest.raises(RuntimeError, match="timeout"):
        worker["watch_attendance"]("root", "test", 1)
    assert waits == (pytest.approx([3-delay]) if delay < 3 else [])


def test_parent_observes_without_consuming_and_reaps_only_its_child(worker):
    sender, receiver = socket.socketpair()
    calls = []
    def waitpid(pid, flags):
        calls.append((pid, flags))
        return (0, 0) if len(calls) < 3 else (pid, 0)
    with sender, receiver:
        worker.update(os=SimpleNamespace(waitpid=waitpid, WNOHANG=1, waitstatus_to_exitcode=int),
                      time=SimpleNamespace(monotonic=lambda: 1.0, sleep=lambda _: sender.sendall(b".")))
        status, samples, err = worker["wait_for_attended_owner"](123, receiver.fileno())
        assert status == 0 and [s[2] for s in samples] == [False, True] and err is None
        assert receiver.recv(2) == b".." and calls == [(123, 1)] * 3


def test_failed_observation_still_waits_for_owner(worker):
    calls = []
    def waitpid(pid, flags):
        calls.append((pid, flags))
        return (0, 0) if flags else (pid, 9)
    worker.update(os=SimpleNamespace(waitpid=waitpid, WNOHANG=1, waitstatus_to_exitcode=lambda s: -s))
    status, samples, err = worker["wait_for_attended_owner"](123, -1)
    assert (status, list(samples), err) == (-9, [], "ValueError")
    assert calls == [(123, 1), (123, 0)]


def test_observer_only_reports_evidence_inside_read_boundaries(worker):
    samples = [(0.1, 0.11, True), (1.6, 1.61, False), (1.7, 1.71, True),
               (2.4, 2.45, False), (2.65, 2.66, False)]
    gaps = [dict(observed_monotonic_s=3, gap_s=1.8, read_started_monotonic_s=2.41),
            dict(observed_monotonic_s=6.1, gap_s=3.1, read_started_monotonic_s=None)]
    result = worker["describe_input_during_gaps"](samples, gaps, None)
    first, second = result["gaps"]
    assert first["samples"] == 2
    assert first["last_empty_after_previous_read_s"] == pytest.approx(0.4)
    assert first["readable_before_read_s"] == pytest.approx(0.70)
    assert second["samples"] == 0 and second["max_poll_interval_s"] == pytest.approx(3.1)
    assert second["readable_before_read_s"] is None and second["last_empty_after_previous_read_s"] is None


def test_ssh_parent_returns_readiness_alongside_sealed_report(worker):
    gap = dict(observed_monotonic_s=4, gap_s=2.5, read_started_monotonic_s=4)
    sealed = dict(status="passed", attendance={"gaps": [gap]})
    worker.update(os=SimpleNamespace(fork=lambda: 7), hil_control_root=lambda: "fixture",
                  hil_lookup=lambda *_: {"report": sealed},
                  wait_for_attended_owner=lambda pid, fd: (0, [(2.0, 2.01, True)], None))
    result = worker["detached_firmware_session"](dict(action="safe-pilot", production_service_id="fixture",
                                                     windows_transaction_id="fixture"))
    assert result["status"] == "passed" and "ssh_input_observation" not in sealed
    assert result["ssh_input_observation"]["gaps"][0]["readable_before_read_s"] == pytest.approx(1.99)
