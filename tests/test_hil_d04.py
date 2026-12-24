"""HIL-9Z. Simulated controller peer with bounded serial reads and real app callbacks."""

import json
from dataclasses import asdict, replace

import pytest
from PySide6.QtCore import QObject, QTimer

import Machine_FreeRTOS as mfr
from hil_rack import machine, rack_run
from test_execution_dispense_recovery import _open
from test_hil_array_fixture import bounds, profile
from test_hil_four_wells import image, wait_history, workload
from test_recovery_reader_boundaries import _Port, _ack, _frame, _status, _tlv
from test_regulator_motion_recovery import _outcome
from test_stream_history_responsiveness import _history, _make_model
from tests.fakes.pressure_exit import IDS
from tools.qualification.hil import array_observer as obs, d04, d04_replay
from tools.qualification.hil.d04_capture import Collector


def telemetry(seq, position, *, dispense=False, paused=False, executing=False):
    fields = dict(position=position, completed=seq-int(executing), paused=paused)
    if not dispense:
        fields["receipt_field"] = b""
    raw = _status(_outcome(seq=seq), 0, **fields)
    values = {0x12: 2162, 0x13: 1900, 0x14: 2162, 0x15: 1900, 0x32: 1300, 0x33: 3000, 0x34: 20}
    tags = mfr.parse_tlvs(raw[3:-2])
    tags.update({k: v.to_bytes(2, "little") for k, v in values.items()})
    a = _frame(raw[2:3] + b"".join(_tlv(k, v) for k, v in tags.items()))
    b = _status(_outcome(seq=seq), 1, **fields)
    tags = mfr.parse_tlvs(b[3:-2])
    tags.update({0x40: b"\x01\x00", 0x41: b"\x01\x00"})
    return a + _frame(b[2:3] + b"".join(_tlv(k, v) for k, v in tags.items()))


class Peer:
    def __init__(self, run, profile, bounds, probe, trace, geometry):
        self.run = run
        board = run.board
        self.port = board.ser = _Port()
        board.port = "FAKE_MAIN"
        self.reader = board.reader = mfr.SerialReader(self.port)
        self.reader.status_received.connect(board.update_status)
        self.reader.ackReceived.connect(board._on_any_ack)
        board._start_ack_wait = mfr.Machine._start_ack_wait.__get__(board)
        self.capture = Collector(trace, run.controller, profile, bounds, self.reader, IDS[1], geometry=geometry)
        read, write = self.port.read, self.port.write

        def receive(size):
            data = read(size)
            trace.record("read", (bytes(data), self.port.in_waiting))
            return data

        def transmit(frame, operation):
            self.capture.before_write(frame)
            return operation(frame)

        self.transmit = transmit

        def send(frame):
            if frame[2] == mfr.CMD_MAP["DISPENSE"] and not run.credits:
                probe.start("busy")
            return self.transmit(frame, write)

        self.port.read = receive
        self.port.write = send
        save = run.controller._record_array_progress

        def progress(**values):
            trace.record("saving", values["well_id"])
            result = save(**values)
            if result is not False:
                trace.record("saved", obs.snapshot(run.experiment))
            return result

        run.controller._record_array_progress = progress
        for well in run.controller.model.well_plate.get_all_wells_with_reactions():
            def credit(stock, count, name=well.well_id, original=well.record_stock_print):
                trace.record("credit", (name, stock, count))
                return original(stock, count)
            well.record_stock_print = credit

    def feed(self, data):
        self.port.append_inbound(data)
        while self.port.in_waiting:
            batch = self.reader._read_batch()
            assert batch
            for signal, frame in batch:
                self.capture.delivery(frame)
                signal.emit(frame)
            self.run.board.pump_send_queue()

    def status(self, **fields):
        self.feed(telemetry(self.run.last, tuple(self.run.position[k] for k in "XYZ"), **fields))

    def handoff(self, name):
        self.status()
        run = self.run
        assert not run.pending.exists()
        run.inventory(name in ("loaded", "parked"))
        self.capture.handoff(name)

    def pickup(self):
        self.run.click()

    def start_array(self):
        self.run.controller.print_array(evap_plate_dock_confirmed=True)

    def return_head(self):
        self.run.click()

    def drain(self, wait, *, pause_after=None):
        run = self.run
        for _ in range(50):
            if not run.queue:
                return
            cmd = run.queue[0]
            assert cmd.status == "Sent" and cmd.frame in self.port.writes
            assert cmd.command_number == run.last + 1
            run.last += 1
            self.feed(_ack(mfr.CMD_QUEUE_ACK, run.last, _tlv(mfr.ACK_TLV_RESULT, bytes([1]))))
            op = cmd.command_type
            if op == "ABSOLUTE_XY":
                run.position.update(X=cmd.param1, Y=cmd.param2)
            elif op == "ABSOLUTE_Z":
                run.position.update(Z=cmd.param2)
            pause = op == "DISPENSE" and len(run.credits) + 1 == pause_after
            if pause:
                wait()
                assert run.controller.pause_commands()
            self.status(dispense=op == "DISPENSE", paused=pause)
            if pause:
                assert len(run.credits) == 2 and run.mm.paused and not run.queue
                assert run.controller.resume_commands()
                run.board.pump_send_queue()
                self.status(dispense=True)
        pytest.fail("Queue did not drain")


@pytest.fixture
def journey(rack_run, profile, bounds, tmp_path, qtbot, experiment_model_factory):
    return rehearse(rack_run, profile, bounds, tmp_path, qtbot, experiment_model_factory)


def rehearse(run, profile, bounds, tmp_path, qtbot, experiment_model_factory, *, geometry=None):
    model = _make_model(tmp_path)
    stream = _history(model, 0, 96)
    trace = obs.Observer()
    probe = obs.HistoryProbe(QObject(), model.calibration_memory_store, stream, trace)
    peer = Peer(run, profile, bounds, probe, trace, geometry)
    timer = QTimer()
    timer.timeout.connect(lambda: trace.record("beat"))
    timer.start(5)

    run.history_pairs = 0

    def wait():
        assert not run.board._pending_acks
        run.history_pairs += wait_history(qtbot, probe, lambda: peer.status(executing=bool(run.queue)))
        assert not any(e.kind == "error" for e in trace.events)

    try:
        d04.run_offline(peer, probe, wait)
        _, reopened = _open(experiment_model_factory, run.experiment)
        assert peer.capture.returned and peer.capture.failure is None
        return peer.capture.route, trace.events, obs.snapshot(reopened)
    finally:
        timer.stop()
        run.board._cancel_pending_acks()
        if probe.pending:
            probe.cancel()


def test_journey(journey, image, tmp_path, rack_run):
    route, events, reopened = journey
    result = d04_replay.assess(route, events, reopened)
    run = result["printing"]
    assert run["between_wells"] and len(run["ack_ns"]) == len(route.commands) == 33
    assert [r["well"] for r in run["wells"]] == ["A1", "B1", "C1", "D1"]
    assert [r["receipt_count"] for r in run["wells"]] == [2] * 4
    assert reopened.decode()[0].state.value == "completed"
    assert result["resources"] is None and result["history"]["busy"]["validations"] == 96
    assert not result["admitted"] and not result["physical_qualification"]
    assert run["sent"] == [39 + rack_run.history_pairs] * 2
    pressure = dict(image, data=workload(run["sent"]))
    checked = d04_replay.assess(route, events, reopened, pressure=pressure)
    assert checked["printing"] == run
    assert len(checked["resources"]["observed"]) == 18
    assert not checked["resources"]["active_paths_verified"]
    report = checked["coverage"]
    assert not report["qualified"] and report["tasks"]["FlashMon"]["coverage"] == "unseen"
    assert report["tasks"]["Status"]["peak_used_words"] == 512 - 197
    assert report["tasks"]["HomeX"]["free_words"][0] is None
    assert len(report["scan_us"]) == len(report["minimum_heap_bytes"]) == 3
    assert run["split_writes"] > 0
    assert run["pickup_ns"] + run["array_ns"] + run["return_ns"] == run["total_ns"]
    assert [(e.value[0], e.value[1]) for e in events if e.kind == "handoff"] == [
        ("ready", (250, 250, 250)), ("loaded", (8000, 5000, 8000)),
        ("parked", (6000, 1500, 5000)), ("returned", (14000, 5000, 8000))]
    # Retain the disposable evidence in the isolated pytest directory.
    def encode(value):
        if isinstance(value, bytes):
            return {"hex": value.hex()}
        return asdict(value)

    (tmp_path / "synthetic-d04.json").write_text(json.dumps(
        dict(source="Windows simulated Water", route=route, events=events, reopened=reopened,
             pressure=pressure, report=checked), default=encode), encoding="utf-8")


def _alter_status(events, start, tag, value, *, position=False):
    # Preserve actual burst sizes, CRC and callback order.
    result = list(events)
    i, j = [k for k in range(start, len(events)) if events[k].kind == "read"][:2]
    a, b = events[i].value[0], events[j].value[0]
    burst = a + b
    offset = 4 + burst[1] if position else 0
    end = offset + burst[offset + 1] + 4
    tags = mfr.parse_tlvs(burst[offset+3:end-2])
    assert len(tags[tag]) == len(value)
    tags[tag] = value
    frame = _frame(bytes([mfr.CMD_STATUS]) + b"".join(_tlv(k, v) for k, v in tags.items()))
    burst = burst[:offset] + frame + burst[end:]
    result[i] = replace(events[i], value=(burst[:len(a)], len(b)))
    result[j] = replace(events[j], value=(burst[len(a):], 0))
    return result


def test_replay_refusals(journey, image):
    route, events, reopened = journey
    tx = [i for i, e in enumerate(events) if e.kind == "write"]
    marks = [i for i, e in enumerate(events) if e.kind == "handoff"]
    resume = next(i for i in tx if events[i].value[0][2] == mfr.CMD_MAP["RESUME"])
    saved = [e.value for e in events if e.kind == "saved"]

    def reject(trace, reason, disk=reopened, **options):
        with pytest.raises(ValueError, match=reason):
            d04_replay.assess(route, trace, disk, **options)

    def substitute(index, value):
        return events[:index] + [replace(events[index], value=value)] + events[index+1:]

    for index in (tx[3], tx[4], tx[7], tx[-3], tx[-2]):
        frame, *rest = events[index].value
        wrong = mfr.build_frame(frame[2], int.from_bytes(frame[6:10], "little"), p1=17, p2=18, p3=19)
        reject(substitute(index, (wrong, *rest)), "Unexpected frame")
    for i in marks:
        reject(events[:i] + events[i+1:], "handoff|withdrawal")
    reject(substitute(marks[1], ("loaded", route.seat, route.recipe.initial)), "handoff")
    reject(substitute(marks[2], ("parked", route.plate.parking[-1], saved[-1])), "unfinished plan")
    reject(events, "Reopened", disk=saved[-1])
    reject(substitute(tx[-1], (events[tx[-1]].value[0], saved[-1], *events[tx[-1]].value[2:])),
           "Progress changed")
    reject(events[:resume] + events[resume+1:], "B1 Pause|released without Resume")
    reject(_alter_status(events, 0, 0x20, bytes(4), position=True), "Wrong retired position")
    reject(_alter_status(events, 0, 0x14, (2163).to_bytes(2, "little")), "Water telemetry")
    reject(_alter_status(events, 0, 0x40, bytes(2), position=True), "Regulation inactive")
    first_split = next(i for i in tx if events[i].value[-1])
    burst_start = max(i for i in range(first_split) if events[i].kind == "read")
    reject(_alter_status(events, burst_start, 0x54, bytes(4), position=True), "Invalid position suffix")
    reject(substitute(first_split, (events[resume].value[0], *events[first_split].value[1:])),
           "during split status")
    b1 = int.from_bytes(events[tx[tx.index(resume)-2]].value[0][6:10], "little")
    reject(_alter_status(events, resume, 0x59, _outcome(seq=b1, counts=(6,) * 4, reason=2), position=True),
           "Changed B1 receipt")
    reject(events, "status delivery", pressure=image)
    reject(events, "recorder HELLO", pressure=dict(image, runs=(1, 2**31, 3)))
    reject([e for e in events if e.kind != "beat"], "heartbeat")


@pytest.mark.parametrize("field,wrong", [("Pressure_P", 6007), ("Pressure_R", 6007),
                                           ("Pressure_P", 1199), ("Pressure_R", 1199),
                                           ("Tar_refuel", 1899), ("Disp_freq", 21),
                                           ("Print_width", 1301), ("Refuel_width", 3001)])
def test_water_envelope(field, wrong):
    row = dict(Pressure_P=2162, Pressure_R=1900, Tar_print=2162, Tar_refuel=1900,
               Print_width=1300, Refuel_width=3000, Disp_freq=20)
    d04.water_status(row)
    row[field] = wrong
    with pytest.raises(ValueError):
        d04.water_status(row)


@pytest.mark.parametrize("case", ["slot", "plate", "water", "return", "idle", "identity", "preset", "regulation"])
def test_refuse_before_load(rack_run, profile, bounds, case):
    run = rack_run
    controller = run.controller
    before = obs.snapshot(run.experiment)
    if case == "slot":
        run.rack.slots[0].confirmed = False
    if case == "plate":
        controller.model.well_plate.get_current_plate_name = lambda: "other"
    if case == "water":
        run.head.get_reagent_name = lambda: "Calibration"
    if case == "return":
        # This leg is unique to the return. Detect its collision before pickup.
        controller.check_collision = lambda a, b: a["X"] == 1000 and b["X"] == 8000
    if case == "preset":
        profile["print_pressure"] = 0.6001
    if case == "regulation":
        run.mm.regulating_print_pressure = False
    if case == "idle":
        controller.expected_position["X"] += 50
    with pytest.raises(ValueError):
        d04.plan(controller, profile, bounds, "" if case == "identity" else "reader", IDS[1])
    assert not run.wire.writes and not run.queue and not run.pending.exists()
    assert obs.snapshot(run.experiment) == before


def test_real_water_encoding(rack_run):
    run = rack_run
    encoded = tuple(map(run.board.convert_to_raw_pressure, (0.6, 0.3)))
    assert encoded == d04.WATER_COUNTS
    from tools.qualification.hil.array_fixture import WATER_REPORTED
    assert tuple(map(run.mm.convert_to_psi, encoded)) == WATER_REPORTED
