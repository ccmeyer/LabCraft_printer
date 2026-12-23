"""Isolated Pi-owner lifecycle. Synthetic option, SAFE and CP2102 bytes, never device access."""
import base64
from contextlib import closing, contextmanager
from copy import deepcopy
from hashlib import sha256
import json
from functools import partial
from pathlib import Path
import sqlite3
from threading import Event, Thread
from time import monotonic
from types import SimpleNamespace
from uuid import uuid4

import pytest

from test_firmware_safe_hil import _safe_report
from test_hil_d04_development import configured, image
from test_hil_four_wells import workload
from test_inhibited_pair import release_safe
from test_passive_startup import startup_check
from tools import firmware_state, hil_pilot_contract as contract, pi_hil_session as hil
from tools.qualification.hil import batch, d04_monitored as water, d04_operator
from tools.qualification.hil import d04_qualification as plan, exit_evidence, inhibited, inhibited_evidence as proof
from tools.qualification.hil.batch import digest

BOOT = "disposable-d04-owner"
STAMP = "2026-12-22T12:00:00+00:00"
NAME = "Test observer"
DIAGNOSTICS = b"".join(
    (f"LC-DIAG [Home {axis}] lim pin={pin} activeHigh=1 initial_raw=released "
     "initial_stable=released stable_cycles=0 timebase=1\n").encode()
    for axis, pin in ((2, 1024), (1, 512), (0, 64), (3, 2048), (4, 4096))) + (
    b"LC-DIAG [PReg] START port=0 handle=0x20001200\nLC-DIAG [PReg] START port=1 handle=0x20002300\n" * 2)


def option(session):
    header = 'Found DFU: [0483:df11] ver=2200, devnum=16, cfg=1, intf=0, path="3-1", alt='
    lines = [header + f'{alt}, name="{name}", serial="STM32FxSTM32"'
             for alt, name in enumerate(("@Internal Flash /0x08000000/04*016Kg,01*064Kg,03*128Kg",
                                         "@Option Bytes /0x1FFFC000/01*016 e"))]
    block = bytes([32, 170]) + bytes(14)
    return dict(session=session, boot=BOOT, request="candidate-1", devnum=16,
                candidate=exit_evidence.BUILD[0], predecessor=contract.INHIBITED_RELEASE,
                policy=contract.watchdog_option_policy(), descriptors=lines, samples=[block.hex()] * 2,
                wdg_sw=1, observed_utc=STAMP, sha256=sha256(block).hexdigest())


def safe(run):
    raw = _safe_report()
    raw.update(run_id=run, host_checks=[dict(name=key, details=dict(run_id=run), **{"pass": True})
                                      for key in ("hello_ack", "goodbye_ack", "goodbye_done")])
    rows = {row["test_id"]: row for row in raw["results"]}
    stamp = contract.INHIBITED_RELEASE_STAMP if run in (10, 13) else exit_evidence.BUILD[1]
    rows[1006].update(name="fw_build_info", metrics=dict(build_epoch=stamp, version_len=len(stamp)))
    rows[1041].update(name="crash_record_retained_safe", metrics=dict(
        boot=75, reset="pin", fault="none", wdg_ct=0, pending=0, fault_ct=0,
        wdg_late="none", sticky=1, sticky_ct=10, raw_sr=3))
    rows[1042].update(name="watchdog_supervisor_safe", metrics=dict(
        enabled=1, arm_result="armed", live_n=4, req_n=4, recovery_boot=0, late_task="none", raw_sr=0, sticky_ct=0))
    if run in (10, 13):
        release_safe(raw, 73 if run == 10 else 75)
    if run == 11:
        raw.update(startup_reset_report=dict(boot_count=75, reset_seq32=run, reset_cause=2, reset_flags=5,
                   watchdog_sticky_count=10, watchdog_raw_sr=3, fault_count=0, watchdog_count=0,
                   last_fault=0, active_command=0, watchdog_late_task=0, recovery_boot=0))
        raw["host_checks"].append(startup_check(run))
    return raw


def isolated(request):
    assert request["shared_python"] == "no-device" and request["operator"] == NAME


def child(pipe, status, target, installation, build, fault):
    from PySide6.QtWidgets import QApplication
    from hil_water_port import WaterPort
    from tools.qualification.hil import d05_history

    qt = QApplication.instance() or QApplication([])
    exit_evidence.BUILD = build
    contract.LC001_MACHINE_UUID = installation.request["machine_uuid"]
    contract.INHIBITED_RELEASE = installation.request["d04"]["plan"]["release"][1]
    inhibited.hil = SimpleNamespace(hil_clock=monotonic, hil_boot_id=lambda: BOOT,
                                    hil_control_root=lambda: target.parent / "owner")
    water.authority = isolated
    water.Installation.checkout = lambda self, repo: isolated(self.request)
    port = WaterPort()
    jobs = d05_history.prepare(target.parent)

    def factory(*args, **kwargs):
        if fault == "changed-install":
            path = Path(installation.context["state_path"])
            path.write_bytes(path.read_bytes() + b"\n")
        return port.open_fake(*args, **kwargs)

    try:
        with pipe:
            water.child(pipe, status, target, installation, serial_factory=factory, history=jobs)
    finally:
        (target / "peer.json").write_text(json.dumps(dict(hello=getattr(port, "hello", None),
            sent=port.sent, writes=len(port.writes), drops=port.drops, closed=not port.is_open)))
        qt.processEvents()


class Reviewer:
    reviewer = NAME

    def __init__(self, fault):
        self.fault = fault
        self.questions = []

    def review_application(self, *recording):
        return water.d04_session.review_application(*recording)

    def review(self, prompt, monitor):
        monitor()
        self.questions.append(prompt["stage"])
        if self.fault in ("stop", "unclear") and prompt["stage"] == "loaded":
            return None
        return self.inspect(prompt, monitor)

    def inspect(self, prompt, monitor):
        monitor()
        if self.fault != "unclear" or "stage" in prompt:
            return dict(challenge=digest(prompt), checks=dict.fromkeys(prompt["checks"], True),
                        reviewer=NAME, operator=NAME)


class Bench:
    def __init__(self, root, status, image, patch, fault):
        self.root, self.status, self.image, self.fault = root, status, image, fault
        self.state = root / "firmware.json"
        self.session = str(uuid4())
        self.reviewer = Reviewer(fault)
        self.calls = []
        selected = status["pi"]["development_machine_data"]["selected"]
        self.context = dict(data_root=selected["path"], store_id=selected["store_id"],
                            state_path=str(self.state), machine_id="LC-001")
        release = root / "release.bin"
        release.write_bytes(b"synthetic release")
        self.known = dict(tag="v1.3.1", source_commit=contract.INHIBITED_TAG_COMMIT,
                          artifact_path=str(release), artifact_sha256=sha256(release.read_bytes()).hexdigest())
        patch.setattr(contract, "LC001_MACHINE_UUID", selected["machine_uuid"])
        patch.setattr(contract, "INHIBITED_RELEASE", self.known["artifact_sha256"])
        patch.setattr(batch, "RELEASE", ["v1.3.1", contract.INHIBITED_RELEASE])
        patch.setattr(contract, "C01_IMAGE", exit_evidence.BUILD[0])
        patch.setattr(water, "authority", isolated)
        patch.setattr(inhibited.hil, "hil_boot_id", lambda: BOOT)
        patch.setattr(inhibited, "observe", self.observe)
        patch.setattr(plan, "check_previous", self.previous)
        self.candidate = dict(commit=status["local"]["head"], sha256=exit_evidence.BUILD[0],
                              build_stamp=exit_evidence.BUILD[1])
        self.transition(10)
        self.released = firmware_state.load_state(self.state)
        patch.setattr(plan, "PRIOR", dict(plan.PRIOR, state=self.released.sha256))
        self.request = dict(windows_transaction_id=self.session, pilot_candidates=[self.candidate],
            firmware_state_path=str(self.state), expected_commit=self.candidate["commit"],
            operator=NAME, shared_python="no-device", machine_uuid=selected["machine_uuid"],
            attended_confirmation=contract.APP_CONFIRMATIONS["d04"] if fault != "unready" else "",
            d04=dict(plan=plan.preview(self.candidate), released_state=self.released.sha256))

    def previous(self, db, session, boot):
        assert session == self.session and boot == BOOT
        self.calls.append("prior")
        if self.fault == "prior":
            raise ValueError("wrong D03")

    def transition(self, run):
        released = run in (10, 13)
        raw = safe(run)
        folder = self.root / str(run)
        folder.mkdir()
        report = folder / "safe.json"
        report.write_text(json.dumps(raw))
        collector = dict(path=str(report), sha256=sha256(report.read_bytes()).hexdigest(), run_id=run,
                         host_handshake_complete=True, failed_host_checks=[],
                         startup_reset_report=raw.get("startup_reset_report"))
        stage = dict(status="passed", collector_evidence=collector, log_sha256=collector["sha256"],
                     safe_validation=dict(report_sha256=collector["sha256"], run_id=run))
        if run == 12:
            return stage
        artifact = Path(self.known["artifact_path"]) if released else folder / "candidate.bin"
        if not released:
            artifact.write_bytes(self.image)
        opts = dict(machine_id="LC-001", operator=NAME, previous_known_good_released=self.known,
                    source_commit=contract.INHIBITED_TAG_COMMIT if released else self.candidate["commit"],
                    artifact_path=artifact, artifact_sha256=sha256(artifact.read_bytes()).hexdigest(),
                    flash_transaction_id=str(uuid4()) if run == 10 else self.session,
                    safe_evidence_path=report, flash_evidence_path=report)
        if run != 10:
            firmware_state.transition_state(self.state, role="recovery-required", **opts)
        firmware_state.transition_state(self.state, role="released" if released else "development", **opts)
        stage.update(artifact_sha256=opts["artifact_sha256"], pi_boot_id=BOOT, started_at_utc=STAMP,
                     completed_at_utc=STAMP, role="released-restore" if released else "candidate-1",
                     live_build_stamp=contract.INHIBITED_RELEASE_STAMP if released else exit_evidence.BUILD[1],
                     rom_identity=dict(serial="STM32FxSTM32", usb_path="3-1", devnum=16,
                         policy=contract.LC001_WIRED_POLICY, watchdog_option=option(self.session),
                         predecessor_sha256=exit_evidence.BUILD[0] if released else contract.INHIBITED_RELEASE))
        return stage

    def install(self):
        def install():
            self.calls.append("install")
            stage = self.transition(11)
            if self.fault == "option":
                stage["rom_identity"]["watchdog_option"]["samples"][0] = "00" * 16
            db = self.owner.conn
            with db:
                db.execute("INSERT INTO dfu_permits VALUES(?,?,?,?,?,?,?,?,?)",
                    (self.session, "candidate-1", "used", "fake", self.candidate["sha256"], 1, 1,
                     "STM32FxSTM32", "3-1"))
                db.execute("INSERT INTO lc001_readbacks(session,request,expected,observed,refusal,devnum) VALUES(?,?,?,?,?,?)",
                    (self.session, "candidate-1", contract.INHIBITED_RELEASE, contract.INHIBITED_RELEASE,
                     None, 15 if self.fault == "device" else 16))
                db.execute("CREATE TABLE lc001_watchdog_v1(session TEXT,request TEXT,evidence TEXT)")
                db.execute("INSERT INTO lc001_watchdog_v1 VALUES(?,?,?)",
                    (self.session, "candidate-1", json.dumps(stage["rom_identity"]["watchdog_option"])))
            return stage
        report = self.owner.execute("candidate-1", "candidate", self.owner.candidates[0], install, timeout_s=340)
        report["source_commit"] = "stale" if self.fault == "source" else self.candidate["commit"]
        if self.fault == "receipt":
            report["log_sha256"] = "stale"
        return report

    def continuity(self, before):
        return firmware_state.load_state(self.state).sha256

    def idle(self):
        self.calls.append("idle")
        return self.fault != "busy"

    def adapter(self):
        entry = partial(child, build=exit_evidence.BUILD, fault=self.fault)
        return water.PilotBench(self.image, self.released, self.context, self.status, self.reviewer,
                                self.continuity, self.install, self.collect, self.idle, entry)

    @contextmanager
    def observe(self, folder, python, clock, session, *, water):
        assert water and python == "no-device" and session == self.session
        self.calls.append("observer")
        reader = dict(id=str(uuid4()), pid=45, started=clock(), ready=clock())
        yield SimpleNamespace(poll=lambda: None), reader
        peer = json.loads((folder / "water/peer.json").read_text())
        data = workload(peer["sent"], ids=(11, self.recording[0].recipe.hello, 12))
        detail = DIAGNOSTICS if self.fault != "bad-debug" else DIAGNOSTICS + b"LC-DIAG [Home] failure latched\n"
        reader.update(closed=clock()+60, log=base64.b64encode(data).decode(),
                      diagnostics=base64.b64encode(detail).decode(),
                      holder=dict(adapter=data.splitlines()[0].decode(), sole_reader=45))
        self.calls.append("drain")

    @property
    def recording(self):
        return water.load_recording(self.root / "recording.json")

    def collect(self, role):
        assert role == "inhibited-item-1-witness"
        self.calls.append("closing")
        return self.transition(12)

    def restore(self):
        self.calls.append("restore")
        return self.transition(13)


@contextmanager
def owner_for(bench):
    grant = contract.candidate_grant(bench.request, 1)
    root = bench.root / "owner"
    root.mkdir()
    with hil.PiHilSession.open(root, bench.session, grant, boot=BOOT, clock=monotonic,
            duration=2700, reserve=600, recovery_binding={"release": [contract.INHIBITED_TAG_COMMIT, contract.INHIBITED_RELEASE]}) as owner:
        assert owner.inhibited_grant == digest(grant)  # No synthetic override of the owner.
        bench.owner = owner
        with owner.conn:
            owner.conn.execute("CREATE TABLE inhibited_contact_v1(session TEXT PRIMARY KEY, contact REAL)")
            owner.conn.execute("INSERT INTO inhibited_contact_v1 VALUES(?,?)", (owner.id, owner.clock()))
        done = Event()

        def attend():
            with closing(sqlite3.connect(root / "sessions.sqlite")) as db:
                while not done.wait(.1):
                    with db:
                        db.execute("UPDATE inhibited_contact_v1 SET contact=?", (monotonic(),))
        monitor = Thread(target=attend)
        monitor.start()
        try:
            yield owner
        finally:
            done.set()
            monitor.join()


@pytest.mark.parametrize("case", ["pending", "buffer", "ack", "failed", "replaced", "timeout"])
def test_delivery_at_session_boundary(case, monkeypatch):
    from tools.qualification.hil import d04_session

    clock = [0]
    monkeypatch.setattr(d04_session, "monotonic_ns", lambda: clock[0])
    state = dict(processed_count=0, frame_count=1, buffered_bytes=int(case == "buffer"),
                 read_backlog=False, delivery_failed=case == "failed", stopped=False)
    reader = SimpleNamespace(generation=1, ser=object(), receive_snapshot=state.copy)
    board = SimpleNamespace(reader=reader, ser=reader.ser, _pending_acks=case == "ack",
                            check_if_all_completed=lambda: True)
    collector = SimpleNamespace(controller=SimpleNamespace(machine=board), trace=None, failure=None,
                                reader=reader, generation=1)
    adapter = d04_session.Adapter(collector, 1, lambda: None)
    deliveries = []

    def deliver():
        deliveries.append(True)
        state.update(processed_count=1, buffered_bytes=0)
        if case == "replaced":
            reader.generation += 1
        elif case == "timeout":
            clock[0] += 2_500_000_000

    adapter.service_delivery = deliver
    if case in ("pending", "buffer"):
        adapter._idle()
    else:
        with pytest.raises(ValueError):
            adapter._idle()
    assert len(deliveries) == int(case not in ("ack", "failed"))


def test_water_observer_lifetime():
    item = dict(started=2, observer=dict(pid=45, log=base64.b64encode(b"adapter"),
        diagnostics=base64.b64encode(DIAGNOSTICS), started=0, ready=1, closed=1400,
        holder=dict(adapter="adapter", sole_reader=45)))
    proof.verify_observer(item, profile="d04")
    with pytest.raises(ValueError, match="lifetime"):
        proof.verify_observer(item)
    item["observer"]["closed"] = proof.WATER_OBSERVER_S + .01
    with pytest.raises(ValueError, match="lifetime"):
        proof.verify_observer(item, profile="d04")


def test_water_concurrent_homes():
    lines = DIAGNOSTICS.splitlines(keepends=True)
    for xy in (lines[1:3], lines[1:3][::-1]):
        for regulators in (lines[3:5], lines[3:5][::-1]):
            proof.check_water_diagnostics(b"".join(lines[:1] + xy + regulators + lines[5:]))


@pytest.mark.parametrize("corrupt", [
    DIAGNOSTICS.replace(b"pin=1024", b"pin=512"),
    DIAGNOSTICS.replace(b"initial_raw=released", b"initial_raw=pressed", 1),
    b"".join(DIAGNOSTICS.splitlines(keepends=True)[:3][::-1] + DIAGNOSTICS.splitlines(keepends=True)[3:]),
    DIAGNOSTICS.replace(b"0x20001200", b"0x20001204", 1),
    b"".join(DIAGNOSTICS.splitlines(keepends=True)[:-2]),
    DIAGNOSTICS + b"unexpected failure\n",
], ids=["pin", "pressed", "order", "handle", "resume", "extra"])
def test_water_diagnostic_refusal(corrupt):
    with pytest.raises(ValueError):
        proof.check_water_diagnostics(corrupt)


def test_public_request_closed():
    with pytest.raises(ValueError, match="preview-only"):
        water.authority(dict(action="attended-d04", d04={}))


@pytest.mark.parametrize("fault", [None, "prior", "unready", "source", "receipt", "device", "option",
                                   "busy", "bad-debug", "stop", "unclear", "changed-install", "rejected-stream"])
def test_water_owner(tmp_path, configured, image, monkeypatch, fault):
    bench = Bench(tmp_path, configured, image["image"], monkeypatch, fault)
    result = {}
    receipt = None
    with owner_for(bench) as owner:
        panel = d04_operator.Panel.attending(bench.request["operator"], owner.id)
        assert panel.operator == panel.reviewer == NAME and panel.session == owner.id
        blocked = fault in ("unclear", "changed-install", "rejected-stream")
        if fault == "rejected-stream":
            def refuse(*args):
                raise ValueError("Credit with unread evidence")
            monkeypatch.setattr(water.d04_session, "review_application", refuse)
        commands = iter([0, None])

        def dispatch(index):
            nonlocal receipt
            assert index == 0
            if fault:
                with pytest.raises((ValueError, EOFError, OSError)):
                    water.exercise(owner, bench.request, tmp_path, bench.adapter(), result)
            else:
                receipt = water.exercise(owner, bench.request, tmp_path, bench.adapter(), result)

        def close():
            if owner.conn.execute("SELECT 1 FROM requests WHERE session=?", (owner.id,)).fetchone():
                owner.execute("close", "restore", owner.release, bench.restore, timeout_s=340)

        if blocked:
            with pytest.raises(hil.HilMachineBusy):
                owner.serve(lambda remaining: next(commands), dispatch, close)
        else:
            owner.serve(lambda remaining: next(commands), dispatch, close)
        if fault in ("prior", "unready"):
            assert bench.calls == ["prior"]
            if fault == "unready":
                assert bench.reviewer.questions == []
                assert result["item"] == {} and result["clearance"] == "clear"
                for table in ("requests", "inhibited_work_v1", "hil_rack_hold_v1"):
                    if owner.conn.execute("SELECT 1 FROM sqlite_master WHERE name=?", (table,)).fetchone():
                        assert not owner.conn.execute(f"SELECT 1 FROM {table} WHERE session=?", (owner.id,)).fetchone()
            return
        if fault in ("option", "source", "receipt"):
            assert bench.calls == ["prior", "observer", "install", "restore"]
        if fault == "busy":
            assert bench.calls == ["prior", "observer", "install", "idle", "restore"]
        if fault == "device":
            assert bench.calls.count("idle") == 2 and not bench.reviewer.questions
        if fault in ("stop", "unclear", "changed-install"):
            peer = json.loads((tmp_path / "water/peer.json").read_text())
            assert peer["closed"] and peer["drops"] == 0 and result["status"] == "failed"
            if fault == "changed-install":
                assert peer["writes"] == 0
            else:
                assert bench.reviewer.questions == ["open", "loaded"]
        if fault == "rejected-stream":
            assert "retired" not in result and "recording" not in result
            trace = water.decode_recording(base64.b64decode(result["rejected_recording"], validate=True))
            assert trace[0].plate.head == result["work_grant"]["development"]["head"]
            assert len([e for e in trace[1] if e.kind == "credit"]) == 4
        if blocked:
            assert "restore" not in bench.calls and "service" not in result
            assert result["clearance"] == "unconfirmed"
            owner.finish(result, verified=False)
            return
        assert bench.calls[-1] == "restore" and bench.calls.count("install") == bench.calls.count("restore") == 1
        if fault in ("option", "source", "receipt", "busy", "device"):
            assert not bench.reviewer.questions
            return
        state = firmware_state.load_state(bench.state)
        if not fault:
            altered = deepcopy(receipt)
            altered["runs"][0] += 1
            with pytest.raises(ValueError, match="service evidence"):
                water.verify_restoration(owner, dict(result, service=digest(altered)), altered, state)
            assert "recovery" not in result
        water.verify_restoration(owner, result, receipt, state)
        owner.finish(result, verified=True)
        assert result["recovery"]["verified"] and state.role == "released"
        if fault == "stop":
            assert "inspection" in result and "closing" not in bench.calls
            assert result["clearance"] == "clear" and result["status"] == "failed"
        elif fault == "bad-debug":
            assert "service" not in result and result["status"] == "failed" and result["retired"]
            assert bench.calls[-3:] == ["closing", "drain", "restore"]
        else:
            assert bench.reviewer.questions == ["open", "loaded", "withdrawn"]
            assert bench.calls == ["prior", "observer", "install", "idle", "idle", "idle", "closing", "drain", "restore"]
            assert result["service"] == digest(receipt) and not receipt["analysis"]["coverage"]["qualified"]
            assert receipt["runs"] == [11, bench.recording[0].recipe.hello, 12]
            assert json.loads((tmp_path / "water/peer.json").read_text())["drops"] == 40
            for mutate in ("raw", "retired", "operator", "drain"):
                changed = deepcopy(result)
                if mutate == "raw":
                    changed["item"]["observer"]["log"] = ""
                elif mutate == "operator":
                    changed["work_grant"]["operator"] = "other"
                elif mutate == "retired":
                    changed["retired"] = "stale"
                else:
                    changed["item"]["drain_s"] = 0
                with pytest.raises(ValueError):
                    water.replay(bench.request, changed, bench.recording, bench.image)
