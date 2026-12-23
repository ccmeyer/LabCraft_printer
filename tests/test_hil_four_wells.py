"""HIL-9T. Windows only. Real controller, reader, checkpoints and isolated history."""

from dataclasses import replace
from hashlib import sha256
from time import monotonic_ns, sleep
from unittest.mock import Mock

import pytest
from PySide6.QtCore import QObject, QTimer

import Machine_FreeRTOS as mfr
from Controller import Controller
from Model import MachineModel
from test_execution_dispense_recovery import _open
from test_hil_tracked_array import ArrayTrial
from test_recovery_reader_boundaries import _Port, _ack, _frame, _status as _raw_status, _tlv
from test_regulator_motion_recovery import _outcome, machine
from test_stream_history_responsiveness import _history, _make_model
from tests.fakes.pressure_exit import IDS, IMAGE, capture
from tools.hil_pilot_contract import pilot_build_stamp
from tools.qualification.hil import array_observer as obs, array_replay, array_resources, exit_evidence as v5


def _status(outcome, chunk, **options):
    """The array starts with both regulators enabled. Pause suspends both."""
    raw = _raw_status(outcome, chunk, **options)
    if not chunk:
        return raw
    fields = mfr.parse_tlvs(raw[3:-2])
    fields[0x40] = fields[0x41] = int(not options.get("paused")).to_bytes(2, "little")
    return _frame(raw[2:3] + b"".join(_tlv(k, v) for k, v in fields.items()))


class FourWells(ArrayTrial):
    def _start(self, ctrl, board):
        self.experiment_model_owner.require_array_projection()
        ctrl.model.machine_model.get_dispense_frequency_hz = lambda: 20
        self.trace = obs.Observer()
        board.port = "FAKE_MAIN"
        board.ser = self.port = _Port()
        board.reader = self.reader = mfr.SerialReader(self.port)
        self.reader.status_received.connect(board.update_status)
        self.reader.ackReceived.connect(board._on_any_ack)
        board._start_ack_wait = mfr.Machine._start_ack_wait.__get__(board)
        wells = ctrl.model.well_plate.get_all_wells_with_reactions()
        targets = tuple((w.well_id, (1000+i*100, 2000, 300)) for i, w in enumerate(wells))
        for well, (_, xyz) in zip(wells, targets, strict=True):
            well.assign_coordinates(*xyz)
        self.recipe = obs.Recipe(obs.snapshot(self.em), targets, self.sid, board._regulator_session,
                                 self.reader.generation, IDS[1])
        ctrl.expected_position = dict(X=800, Y=2000, Z=300)
        ctrl.set_absolute_coordinates = Controller.set_absolute_coordinates.__get__(ctrl)
        mm = ctrl.model.machine_model
        mm.regulating_refuel_pressure = True
        mm.regulation_state_changed = Mock()

        def regulators(row):
            if "print_active" in row:
                MachineModel.update_regulation_state(mm, row["print_active"], row["refuel_active"])

        board.status_updated.connect(regulators)
        mm.pause_commands.side_effect = lambda: setattr(mm, "paused", True)
        mm.resume_commands.side_effect = lambda: setattr(mm, "paused", False)
        read = self.port.read

        def observe_read(size):
            data = read(size)
            self.trace.record("read", (bytes(data), self.port.in_waiting))
            return data

        self.port.read = observe_read

        trace = self.trace

        class Credits(list):
            def append(self, value):
                trace.record("credit", value)
                super().append(value)

        self.credits = Credits()
        save = ctrl._record_array_progress

        def progress(**kwargs):
            self.trace.record("saving", kwargs["well_id"])
            result = save(**kwargs)
            if result is not False:
                self.trace.record("saved", obs.snapshot(self.em))
            return result

        ctrl._record_array_progress = progress
        assert ctrl._start_array_run_context()

    def idle(self):
        for chunk in (0, 1):
            self.feed(_status(_outcome(seq=40), chunk, completed=40, receipt_field=b""))

    def begin(self):
        self.idle()
        assert self.ctrl._fill_array_lookahead(), self.ctrl.error_occurred_signal.calls

    def _send(self, frame):
        self.trace.write(frame, self.reader, self.em)
        super()._send(frame)

    def feed(self, data=b""):
        self.port.append_inbound(data)
        batch = self.reader._read_batch()
        assert len(batch) == 1
        for signal, frame in batch:
            self.trace.delivery(frame)
            signal.emit(frame)
        return self.reader.receive_snapshot()["buffered_bytes"]

    def pause_and_resume(self, seq):
        assert self.ctrl.pause_commands()
        self.feed(_status(_outcome(seq=seq), 0, completed=seq-1, paused=True, receipt_field=b""))
        assert len(self.sends) == 2
        assert self.ctrl.resume_commands()
        self.feed(_status(_outcome(seq=seq), 1, completed=seq-1, receipt_field=b""))

    def reopen(self):
        assert len(self.credits) == 4
        _, em = _open(self.factory, self.em)
        return obs.snapshot(em)

    def acknowledge(self):
        for event in self.trace.events:
            if event.kind == "write" and event.value[0][2] in (mfr.CMD_MAP["ABSOLUTE_XY"], mfr.CMD_MAP["WAIT"]):
                num = int.from_bytes(event.value[0][6:10], "little")
                if num > getattr(self, "motion", 0):
                    self.motion = num
                    self.feed(_ack(mfr.CMD_QUEUE_ACK, num, _tlv(mfr.ACK_TLV_RESULT, bytes([1]))))
        frame = self.sends[-1][0]
        seq = int.from_bytes(frame[6:10], "little")
        self.feed(_ack(mfr.CMD_QUEUE_ACK, seq, _tlv(mfr.ACK_TLV_RESULT, bytes([mfr.ACK_RESULT_ACCEPTED]))))
        return seq

    def finish(self, index, seq, *, second=None, paused=False):
        outcome = _outcome(seq=seq)
        position = self.recipe.targets[index][1]
        a = _status(outcome, 0, completed=seq, paused=paused)
        b = _status(second or outcome, 1, completed=seq, position=position, paused=paused)
        assert self.feed(a+b) == 68
        self.board.pump_send_queue()
        assert len(self.sends) == index+1 and len(self.credits) == index
        assert self.feed() == 0
        self.board.pump_send_queue()


@pytest.fixture
def array(experiment_model_factory, machine):
    try:
        yield FourWells(experiment_model_factory, machine, replicates=4)
    finally:
        machine._cancel_pending_acks()


def repeat(array, first=0):
    for i in range(first, 4):
        assert len(array.sends) == i+1
        seq = array.acknowledge()
        if i == 1:
            array.pause_and_resume(seq)
        array.finish(i, seq)
    return array.reopen()


def test_inflight_pause(array):
    array.begin()
    reopened = repeat(array)
    report = array_replay.printing(array.recipe, array.trace.events, reopened)
    assert len(report["wells"]) == 4 and not report["between_wells"]


@pytest.mark.parametrize("burst", [True, False], ids=["split-burst", "separate-reads"])
def test_completion_arrives_during_pause(array, burst):
    array.begin()
    array.finish(0, array.acknowledge())
    seq = array.acknowledge()
    assert array.ctrl.pause_commands()
    array.finish(1, seq, paused=True)
    assert array.ctrl.model.machine_model.paused
    events = array.trace.events
    assert [e.value[0][2] for e in events if e.kind == "write"][-1] == mfr.CMD_MAP["PAUSE"]
    assert array.credits == [("A1", array.sid, 10), ("B1", array.sid, 10)]
    saved = obs.snapshot(array.em)
    assert not saved.decode()[1].intents

    assert array.ctrl.resume_commands()
    array.board.pump_send_queue()
    assert len(array.sends) == 2
    release = [_status(_outcome(seq=seq), chunk, completed=seq, position=array.recipe.targets[1][1],
                       receipt_field=b"") for chunk in (0, 1)]
    if burst:
        assert array.feed(b"".join(release)) > 0
        array.board.pump_send_queue()
        assert len(array.sends) == 2 and obs.snapshot(array.em) == saved
        assert array.feed() == 0
    else:
        assert array.feed(release[0]) == 0
        array.board.pump_send_queue()
        assert len(array.sends) == 2 and obs.snapshot(array.em) == saved
        assert [e.value[0][2] for e in events if e.kind == "write"][-1] == mfr.CMD_MAP["RESUME"]
        assert array.feed(release[1]) == 0
    array.board.pump_send_queue()
    reopened = repeat(array, first=2)
    report = array_replay.printing(array.recipe, events, reopened)
    assert report["between_wells"] and report["sent"] == [6, 6]
    assert array.credits == [(name, array.sid, 10) for name in ("A1", "B1", "C1", "D1")]

    # Reintroduce the original early C1 move at the Resume boundary. The
    # independent replay must still reject it even with valid later receipts.
    resume = next(i for i, e in enumerate(events)
                  if e.kind == "write" and e.value[0][2] == mfr.CMD_MAP["RESUME"])
    c1 = next(e for e in events[resume + 1:] if e.kind == "write")
    early = replace(events[resume], value=(c1.value[0], *events[resume].value[1:]))
    with pytest.raises(array_replay.PauseViolation):
        array_replay.printing(array.recipe, events[:resume] + [early] + events[resume:], reopened)


def workload(sent=(6, 6), *, ids=IDS):
    raw = capture("D01+D02", sent=sent, ids=ids, duration_ms=16000)
    parts = raw.split(b"[Perf] 0 begin v=5 ")
    app = parts[2]
    app = app.replace(b"starts=0", b"starts=40").replace(b"admission n=0", b"admission n=80")
    for k, n, us in ((b"phase", 76, 25000), (b"pulseP", 36, 50000), (b"pulseR", 36, 50000)):
        app = app.replace(k+b" n=0 us=0,0,0 bins=0,0,0,0,0,0",
                          k+f" n={n} us={us},{us},{us} bins=0,0,0,0,{n},0".encode())
    for k in (b"dispatch", b"ackwait"):
        app = app.replace(k+b" n=1 us=3,3,3 bins=1,", k+b" n=9 us=3,3,3 bins=9,")
    parts[2] = app
    return b"[Perf] 0 begin v=5 ".join(parts).replace(b"stack Status words=150", b"stack Status words=197")


@pytest.fixture
def image(monkeypatch):
    monkeypatch.setattr(v5, "BUILD", (sha256(IMAGE).hexdigest(), pilot_build_stamp(IMAGE)))
    return dict(data=workload(), image=IMAGE, boot=75, runs=IDS)


def test_stack(image):
    result = array_resources.resources(**image, sent=(6, 6))
    assert result["observed"]["HomeX"]["generations"] == [2, 3]
    assert result["record"]["sessions"][1]["intervals"]["phase"]["n"] == 76


def wait_history(qtbot, probe, sample):
    """The simulated board keeps reporting while the isolated worker is busy."""
    previous = count = 0

    def complete():
        nonlocal previous, count
        now = monotonic_ns()
        if now - previous >= 200_000_000:
            sample()
            previous = now
            count += 1
        return probe.pending is None

    qtbot.waitUntil(complete, timeout=20000)
    return count


def test_history_array(image, array, qtbot, tmp_path):
    model = _make_model(tmp_path)
    stream = _history(model, 0, 96)
    probe = obs.HistoryProbe(QObject(), model.calibration_memory_store, stream, array.trace)
    timer = QTimer()
    timer.timeout.connect(lambda: array.trace.record("beat"))
    timer.start(5)

    pairs = 7

    def sample():
        if not array.sends:
            return array.idle()
        seq = int.from_bytes(array.sends[-1][0][6:10], "little")
        completed = seq - int(len(array.credits) == 1)
        for chunk in (0, 1):
            array.feed(_status(_outcome(seq=seq), chunk, completed=completed, receipt_field=b"",
                               position=array.recipe.targets[len(array.sends)-1][1]))

    def wait():
        nonlocal pairs
        if len(array.credits) == 1:
            # B1 is already on the wire. Its ACKs must be delivered before
            # the history callback is allowed to occupy the event loop.
            assert len(array.sends) == 2 and not array.board._pending_acks
        pairs += wait_history(qtbot, probe, sample)
        assert all(e.kind != "error" for e in array.trace.events)

    try:
        reopened = obs.run_offline(array, probe, wait)
    finally:
        timer.stop()
        if probe.pending:
            probe.cancel()
    events = array.trace.events
    ordinary = array_replay.assess(array.recipe, events, reopened)
    assert not ordinary["admitted"] and ordinary["resources"] is None
    assert ordinary["printing"]["sent"] == [pairs, pairs]
    assert [w["well"] for w in ordinary["printing"]["wells"]] == ["A1", "B1", "C1", "D1"]
    assert all(w["receipt_count"] == 2 for w in ordinary["printing"]["wells"])
    assert ordinary["history"]["refresh"]["validations"] == 96
    instrumented = array_replay.assess(array.recipe, events, reopened, pressure=dict(image, data=workload((pairs, pairs))))
    assert instrumented["printing"] == ordinary["printing"]
    assert len(instrumented["resources"]["observed"]) == 18
    assert ordinary["open_checks"] == ["Pause at the completed well boundary"]
    stale = next(e for e in events if e.kind == "result" and e.value[0] == "busy")
    changed = list(events)
    changed[events.index(stale)] = replace(stale, value=("busy", dict(stale.value[1], worker_done_ns=0), False))
    with pytest.raises(ValueError, match="worker clock"):
        array_replay.assess(array.recipe, changed, reopened)
    with pytest.raises(ValueError, match="Stale"):
        array_replay.assess(array.recipe, events+[obs.Event(events[-1].at, "stale")], reopened)
    with pytest.raises(ValueError, match="delivery"):
        array_replay.assess(array.recipe, events, reopened, pressure=image)


@pytest.mark.parametrize("old,new", [
    (b"phase n=76", b"phase n=79"),
    (b"pulseR n=36", b"pulseR n=39"),
    (b"25000,25000,25000", b"24999,25000,25000"),
    (b"50000,50000,50000", b"49999,50000,50000"),
    (b"starts=40", b"starts=39"),
    (b"admission n=80", b"admission n=79"),
    (b"stack Status words=197", b"stack Status words=127"),
    (b"flash_n=0 flash_words=0", b"flash_n=1 flash_words=256"),
    (b"boot=75", b"boot=76"),
    (b"flags=0", b"flags=32"),
    (b"peaks pairs=0 done=0", b"peaks pairs=40 done=80"),
    (b"CLOSED", b""),
])
def test_invalid_array_recording(image, old, new):
    data = image["data"]
    assert old in data
    with pytest.raises(ValueError):
        array_resources.resources(**dict(image, data=data.replace(old, new)), sent=(6, 6))


def test_limits_and_existing_routes(image):
    data = image["data"].replace(b"minimum=14000", b"minimum=11999")
    result = array_resources.resources(**dict(image, data=data), sent=(6, 6))
    assert "11999" in str(result["review"])
    for case in ("C04", "D01+D02", "D04"):
        with pytest.raises(ValueError):
            v5.review(**image, case=case)
    for case in ("C04", "D01+D02"):
        with pytest.raises(ValueError):
            array_resources.resources(**dict(image, data=capture(case, sent=(6, 6))), sent=(6, 6))


def test_buffered_contradiction_blocks_dispatch(array):
    array.begin()
    seq = array.acknowledge()
    array.finish(0, seq, second=_outcome(seq=seq, counts=(6,)*4, reason=2))
    assert not array.credits and len(array.sends) == 1
    assert array.em.has_interrupted_dispense()
    with pytest.raises(ValueError):
        array_replay.printing(array.recipe, array.trace.events, obs.snapshot(array.em))


def test_progress_failure_stops_after_current_well(array, monkeypatch):
    array.begin()

    def reject(*args, **kwargs):
        raise OSError("synthetic failed progress save")

    monkeypatch.setattr(array.em, "create_progress_file", reject)
    array.finish(0, array.acknowledge())
    assert len(array.sends) == 1 and len(array.credits) == 1
    assert not any(e.kind == "saved" for e in array.trace.events)
    assert array.ctrl._complete_array_finalize.called
    with pytest.raises(ValueError):
        array_replay.printing(array.recipe, array.trace.events, obs.snapshot(array.em))


def test_mutated_observations_and_slow_save(array, monkeypatch):
    array.begin()
    save = array.em.create_progress_file

    def slow(*args, **kwargs):
        sleep(0.01)
        return save(*args, **kwargs)

    monkeypatch.setattr(array.em, "create_progress_file", slow)
    reopened = repeat(array)
    events = array.trace.events
    run = array_replay.printing(array.recipe, events, reopened)
    assert min(w["save_ns"] for w in run["wells"]) >= 9_000_000

    def reject(changed, **kwargs):
        with pytest.raises(ValueError):
            array_replay.printing(kwargs.get("recipe", array.recipe), changed, kwargs.get("disk", reopened))

    reject(events, disk=array.recipe.initial)
    reject(events, recipe=replace(array.recipe, session=124))
    reject(events, recipe=replace(array.recipe, generation="stale"))
    reject(events, recipe=replace(array.recipe, targets=array.recipe.targets[::-1]))
    for kind in ("saved", "credit", "delivery", "write", "read"):
        i = next(j for j, e in enumerate(events) if e.kind == kind)
        reject(events[:i]+events[i+1:])
        reject(events[:i]+[events[i]]+events[i:])
    # Replace both raw copies while preserving frame length, CRC and read splits.
    # Correct aggregate totals cannot rescue per-well mismatches.
    def replace_burst(source, index, *, count=10, xyz=None, completed=None):
        start = [i for i, e in enumerate(source) if e.kind == "read" and e.value[1]][index]
        seq = run["wells"][index]["sequence"]
        receipt = _outcome(seq=seq, requested=count, counts=(count,)*4)
        position = xyz or array.recipe.targets[index][1]
        pair = b"".join(_status(receipt, c, completed=seq if completed is None else completed,
                               position=position) for c in (0, 1))
        a, b = source[start], source[start+2]
        assert len(a.value[0]) == 259 and a.value[1] == len(b.value[0]) == 137
        return source[:start]+[replace(a, value=(pair[:259], 137)), source[start+1],
                               replace(b, value=(pair[259:], 0))]+source[start+3:]

    reject(replace_burst(replace_burst(events, 1, count=9), 2, count=11))
    reject(replace_burst(events, 0, xyz=(9000, 2000, 300)))
    reject(replace_burst(events, 0, completed=42))
    reject([replace(e, at=e.at+2_500_000_000) if i > 1 else e for i, e in enumerate(events)])


def test_invalidated_lookup_never_publishes(tmp_path, qtbot, monkeypatch):
    model = _make_model(tmp_path)
    stream = _history(model, 0, 2)
    store = model.calibration_memory_store
    trace = obs.Observer()
    probe = obs.HistoryProbe(QObject(), store, stream, trace)
    published = []
    monkeypatch.setattr(store, "publish_advisory_index", published.append)
    probe.start("refresh")
    # The owner changes while a valid scan is pending.
    probe.store = None
    qtbot.waitUntil(lambda: probe.pending is None, timeout=10000)
    assert not published and trace.events[-1].kind == "stale"


def test_app_clock_and_session_differ_from_recorder(image):
    for changed in (dict(runs=(11, 24, 12)), dict(boot=70), dict(image=IMAGE+b"?")):
        with pytest.raises(ValueError):
            array_resources.resources(**(image | changed), sent=(6, 6))
