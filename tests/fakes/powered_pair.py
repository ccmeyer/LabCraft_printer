"""HIL-8E.2. In-memory SAFE wire peer and simulated external measurements only."""
from contextlib import redirect_stdout
from hashlib import sha256
from importlib import util
import json
from pathlib import Path
import time
from types import SimpleNamespace

from tools import hil_pilot_contract as contract
from tools.qualification.hil import batch, batch_evidence as proof, powered
from tools.qualification.hil.batch import digest, require
from .hil_batch import Bench, safe_result


def status(kind, index):
    # The target may still hold the last setpoint. Pressure must be ambient.
    fields = {0x12: 1637, 0x13: 1641, 0x14: 2293 if index == 1 else 2512,
              0x15: 2075, 0x23: 250, 0x24: 500, 0x30: 0 if index == 1 else 200}
    return b"\x02" + b"".join(bytes((tag, width)) + fields.get(tag, 0).to_bytes(width, "little")
                              for tag, width in contract._PASSIVE_STATUS[kind])


def startup(uart, run, boot):
    # Plain 86-byte pin-reset report, including retained (historical) sticky status.
    values = [run, 2, 5, 0, 0, boot, 0, 0, 1, 3, 123, 9, 0, 0, 0, 0, 0, 0]
    widths = [4, 1, 4, 1, 1, 4, 4, 4, 4, 4, 4, 1, 1, 1, 1, 1, 4, 4]
    body = b"".join(bytes((tag, width)) + value.to_bytes(width, "little")
                    for tag, (value, width) in enumerate(zip(values, widths, strict=True), 0x10))
    return uart.frame_payload(bytes((uart.CMD_RESET_REPORT, 1)) + body)


def inventory(run, boot, stamp):
    raw = safe_result(run, boot, "pin", stamp)
    for row in raw["results"]:
        if row["test_id"] == 1041:
            row["metrics"].update(reset="pin", pending=0, fault="none", wdg_late="none",
                                  wdg_ct=0, fault_ct=0, sticky=1, sticky_ct=1, raw_sr=3)
        if row["test_id"] == 1042:
            row.update(name="watchdog_supervisor_safe", metrics=powered.safe_policy()["watchdog"])
    return raw


def post_vent(uart, run, boot, index, hello):
    # Independent conversion sequence is an explicit fixture input, never decoded from UART.
    window = dict(hello=hello, run=run, boot=boot, frames=[])
    reader = uart.FrameReader()
    for n in range(6):
        kind = ("queue", "position")[n % 2]
        time.sleep(.01)
        for octet in uart.frame_payload(status(kind, index)):
            payload = reader.feed(octet)
        row = dict(at=time.monotonic(), payload=payload.hex())
        if kind == "queue":
            row.update(conversions=[101 + n, 102 + n], ages_us=[1000, 2000])
        window["frames"].append(row)
    window["start"] = time.monotonic()
    powered.check_window(window, run, boot, index)
    return window


def collect(folder, role, boot, run, index, check, *, stamp=None):
    # Isolate the actual collector module. Never modify the process-wide serial factory.
    source = Path(__file__).resolve().parents[2] / "tools/run_selftest.py"
    spec = util.spec_from_file_location("tools._simulated_collector", source)
    uart = util.module_from_spec(spec)
    spec.loader.exec_module(uart)
    from tests.test_run_selftest_trace import (
        ChunkedFakeSerial, _bye_ack, _bye_done, _queue_ack, _selftest_done, _selftest_result_metrics,
    )

    entry = role == "entry"
    if stamp is None:
        stamp = proof.RELEASE_STAMP if role == "release" else powered.STAMP
    window = {}
    inventory_rows = inventory(run, boot, stamp)["results"]

    class Wire(ChunkedFakeSerial):
        @property
        def in_waiting(self):
            return sum(map(len, self._chunks))

        def write(self, frame):
            check()
            require(not self.in_waiting, "Collector sent with unread data")
            command = frame[2]
            if command == uart.CMD_HELLO and not self.writes:
                self.hello = time.monotonic()
                answers = [uart.build_control(uart.CMD_HELLO_ACK, 1, run,
                                              bytes([uart.TAG_CAPABILITIES, 4, 15, 0, 0, 0]))]
                if entry:
                    answers.extend([startup(uart, run, boot), uart.frame_payload(status("queue", 1))])
            elif command == uart.CMD_SELFTEST_START and len(self.writes) == 1:
                fields = uart.parse_tlvs(frame[4:-2])
                require(fields[uart.TAG_PROFILE] == b"\x00" and uart.TAG_TEST_ID not in fields,
                        "Only plain SAFE is permitted")
                if role == "witness":
                    window.update(post_vent(uart, run, boot, index, self.hello))
                answers = [_queue_ack(uart, 2, 1, uart.ACK_RESULT_ACCEPTED)]
                for row in inventory_rows:
                    metrics = ";".join(f"{k}={v}" for k, v in row["metrics"].items())
                    answers.append(_selftest_result_metrics(uart, row["test_id"], row["name"], True,
                                                            metrics, run))
                answers.append(_selftest_done(uart, run, 30, 30))
            elif command == uart.CMD_GOODBYE and len(self.writes) == 2:
                answers = [_bye_ack(uart, 3), _bye_done(uart, 3, run)]
            else:
                raise ValueError("Unexpected simulated SAFE request")
            check()
            self._chunks.extend(map(bytearray, answers))
            return super().write(frame)

    wire = Wire([])
    uart.time = SimpleNamespace(time=lambda: (run + .25) / 1000, monotonic=time.monotonic, sleep=time.sleep)
    uart.serial = SimpleNamespace(Serial=lambda *args, **kw: wire)
    report = folder / (role + ".json")
    args = uart.build_parser().parse_args(["--port", "memory", "--profile", "SAFE", "--checkpoint-reset",
                                          "--timeout-ms", "120000", "--progress-timeout-ms", "30000",
                                          "--activity-timeout-ms", "120000", "--status-only-timeout-ms",
                                          "10000", "--out", str(report)])
    with report.with_suffix(".txt").open("x", encoding="utf8") as stream, redirect_stdout(stream):
        rc = uart.run(args, passive_startup=entry)
    require(rc == 0 and len(wire.writes) == 3 and not wire.in_waiting, "Simulated SAFE exchange failed")
    return json.loads(report.read_bytes()), window


class PoweredBench(Bench):
    """Two in-memory apps, independent simulated monitors and a real SAFE parser."""

    def __init__(self, owner, bound, folder):
        super().__init__()
        self.owner, self.bound, self.folder = owner, bound, folder
        self.quiet = True
        self.previous = None
        self.verified_boot = self.boot

    def observe(self, folder, index):
        opened = self.owner.clock()
        super().observe(folder, index)
        self.capture = dict(id=self.reader, pid=100 + index, session=self.owner.id,
                            exclusive=True, opened=opened, ready=self.ready_at)
        plan = self.bound["plan"]
        self.watch()
        require(self.ready_at - opened < self.bound["plan"]["ready_s"], "Reader readiness timeout")

    def watch(self, needed=0):
        self.contact()
        batch.check_owner(self.owner.conn, self.bound, self.owner.clock())
        self.require_reader(self.observer.parent)
        powered.check_capture(self.bound["plan"], self.capture["opened"], self.owner.clock(), needed)

    def installation(self):
        raw = powered.sealed(inventory(900, self.boot, proof.RELEASE_STAMP))
        state = powered.sealed(dict(role="released", source_commit=contract.INHIBITED_TAG_COMMIT,
                                    artifact_sha256=self.image, safe_evidence_sha256=raw["sha256"]))
        baseline = dict(sha256=state["sha256"], evidence=dict(state=state["raw"], safe=raw["raw"]))
        sample = bytes.fromhex("efaa1055efaa1055ff7f0080ff7f0080")
        binding = dict(session=self.owner.id, boot=self.pi_boot, target=self.target, baseline=state["sha256"],
                       candidate=self.bound["plan"]["image"], previous=self.image, request="candidate-1")
        option = dict(binding=binding, samples=[sample.hex()] * 2, wdg_sw=1, sha256=sha256(sample).hexdigest())
        return baseline, option

    def clearance(self):
        proof.check_boundary(self.boundary())
        require(self.quiet and self.verified_boot == self.boot, "Boot, app work or shutdown unconfirmed")
        return dict(at=self.owner.clock(), boot=self.boot, source="simulated independent monitor", fixture=powered.FIXTURE,
                    predecessor=digest(self.previous), conversions=[200, 201], pressure=[1640, 1637],
                    clear=True, standstill=True, valves_closed=True, switches_released=True,
                    drives_idle=True, work_pending=False, fault=False)

    def start(self, bound, index, *, claim=None):
        # The owner holds its write fence only through this simulated edge.
        plan = bound["plan"]
        self.watch()
        if index == 1:
            self.preflight(bound, batch.RELEASE[1])
            baseline, option = self.installation()
            self.baseline = powered.check_install(bound, baseline, option)
            extra = dict(prior=self.image, request="candidate-1", baseline=baseline, option=option,
                         readback=plan["image"])
            self.image = plan["image"]
            self.downloads += 1
        else:
            self.preflight(bound, plan["image"])
            require(not self.resets and self.boot == claim["boot"], "Repeated or foreign reset")
            clearance = self.clearance()
            self.watch()
            pulse = self.owner.clock()
            powered.check_clearance(clearance, self.previous, pulse, self.boot)
            require(pulse <= self.previous["witness"]["closed"] + plan["handoff_s"], "Handoff expired")
            extra = dict(claim=claim, mode=plan["reset"], pulse=pulse, clearance=clearance)
            self.resets += 1
        self.boot += 1
        return extra

    def entry(self, index, extra):
        self.run = int(digest([self.owner.id, index])[:7], 16) + 1
        raw, _ = collect(self.observer.parent, "entry", self.boot, self.run, index, self.watch,
                         stamp=self.bound["plan"]["stamp"])
        idle, = [c for c in raw["host_checks"] if c["name"] == "passive_startup_status"]
        self.capture["entry"] = self.owner.clock()
        return dict(status="passed", observer=self.reader, ready=True, approval=digest(self.bound),
                    downloads=self.downloads, image=self.image, boot=self.boot, idle=idle,
                    safe=raw, safe_sha256=powered.file_digest(self.observer.parent / "entry.json"),
                    reader=dict(self.capture), baseline_summary=self.baseline, **extra)

    def begin_app(self):
        self.watch(self.bound["plan"]["items"][0]["seconds"])
        self.app_started = self.owner.clock()
        self.quiet = False

    def recording(self, index, events):
        data = super().recording(index, events)
        if self.bound["plan"]["recorder"] == 4:
            from .pressure_shutdown import app_windows
            data = app_windows(data)
        before, final = data.rsplit(b"[Perf] 0 begin", 1)
        final = final.replace(b"attempts=1,1 sent=1,1", b"attempts=3,3 sent=3,3")
        for key, n in (("freshP", 6), ("freshR", 6), ("statusTx", 6), ("statusGap", 5)):
            final = final.replace(f"{key} n=1 us=3,3,3 bins=1,".encode(),
                                  f"{key} n={n} us=3,3,3 bins={n},".encode())
        return before + b"[Perf] 0 begin" + final

    def drain(self, index, claim, events):
        plan = self.bound["plan"]
        closed = self.owner.clock()
        require(closed - self.app_started <= plan["app_s"], "App expired")
        self.watch()
        time.sleep(plan["drain_s"])
        batch.heartbeat(self.owner, claim)
        began = self.owner.clock()

        def check():
            self.watch()
            require(self.owner.clock() - began < plan["witness_s"], "Witness expired")

        self.watch(plan["witness_s"] + plan["drain_s"] + 17)
        batch.check_owner(self.owner.conn, self.bound, began,
                          batch.reserve(self.bound, claim["step"]) - plan["app_s"] - plan["drain_s"])
        check()
        raw, window = collect(self.observer.parent, "witness", self.boot, self.run + 9, index, check,
                              stamp=plan["stamp"])
        check()
        done = self.owner.clock()
        time.sleep(plan["drain_s"])
        data = self.recording(index, events)
        self.watch()
        require(data.startswith(self.header) and len(data) <= proof.MAX_CAPTURE, "Invalid reader")
        with self.observer.open("ab") as stream:
            stream.write(data[len(self.header):])
        evidence = powered.file_digest(self.observer.parent / "witness.json")
        self.observer = None
        end = self.owner.clock()
        return dict(request=claim["request"], observer=self.reader, boundary=self.boundary(),
                    reader=dict(self.capture), app_started=self.app_started, app_closed=closed,
                    window=window, safe_closed=done, closed=end, safe=raw, baseline=self.baseline,
                    witness_started=began, safe_sha256=evidence,
                    operator="simulation", observation="simulated clear",
                    capture_ms=int((end - self.capture["opened"]) * 1000), drain_ms=int((end - done) * 1000))

    def restore(self, bound):
        clearance = self.clearance()
        now = self.owner.clock()
        powered.check_clearance(clearance, self.previous, now, self.boot)
        result = super().restore(bound)
        raw, _ = collect(self.folder, "release", self.boot, 900, 0,
                         lambda: self.preflight(bound, batch.RELEASE[1]))
        result.update(clearance=clearance, restore_started=now, safe=raw,
                      safe_sha256=powered.file_digest(self.folder / "release.json"),
                      independent_status=dict(image=self.image, access="released",
                                              processes=self.children, protected=self.protected))
        return result
