"""Drive the dual-X supervisor and native transport through simulated device I/O."""
from datetime import datetime, timedelta, timezone
import hashlib
import importlib
import json
from pathlib import Path
import sys
from uuid import uuid4

import pytest

from tools import hil_pilot_contract as contract, service_motion
from tools.pi_hil_session import hil_digest
from tools.qualification import dual_x_run as dual
from test_driver1_y_run import SimulatedBoard, simulate_ports, tlv
from test_hil_safe_pilot import pilot, bench
from test_pi_development_firmware import firmware


# Minimal excerpts of LC-001 session f5c7d613. The command UART missed its
# one-shot packet, while both independent boot records survived.
ORIGIN = "[YFixture] boot=6 csr=14000003 prior=5 prior_csr=04000003"
BOOT = ("[BOOT] stage=hello_ack reset=soft pending=0 sticky=1 fault=none task=none late=none "
        "cmd=0x00 fault_stage=reset boot=6 sticky_ct=5 raw_sr=3 cfsr=0 hfsr=0 mmfar=0 bfar=0")


def retained_report(run_id, boot):
    checks = [{"name": name, "pass": True, "details": {"run_id": run_id}}
              for name in ("hello_ack", "selftest_start_ack", "goodbye_ack", "goodbye_done")]
    checks[-1]["details"]["observed_seq32"] = run_id
    return {"run_id": run_id, "startup_reset_report": None, "reset_report": None, "host_checks": checks,
            "results": [{"test_id": 1041, "name": "crash_record_retained_safe", "pass": True,
                         "metrics": dict(reset="soft", boot=boot, pending=0, sticky=1, fault="none", task="none",
                                         fault_ct=0, wdg_ct=0, sticky_ct=5, raw_sr=3, wdg_late="none")}]}


def test_retained_boot_requires_both_uarts_and_fresh_safe_evidence():
    def replay(raw, lines):
        return dual.check_reset(raw, 4, 6, {1749915497}, lines, dict(fault_count=0, watchdog_count=0))
    raw = retained_report(1749957828, 6)
    assert replay(raw, [ORIGIN, BOOT]) == "pin_then_startup_recovery"
    assert raw["startup_reset_report"] is None
    for bad in ([BOOT], [ORIGIN], [ORIGIN, ORIGIN, BOOT], [ORIGIN, BOOT, BOOT],
                [ORIGIN.replace("prior=5", "prior=4"), BOOT],
                [ORIGIN.replace("04000003", "24000003"), BOOT],
                [ORIGIN, BOOT.replace("boot=6", "boot=4")], [ORIGIN, BOOT.replace("soft", "pin")]):
        with pytest.raises(ValueError):
            replay(raw, bad)
    for change in (dict(reset_report={}), dict(startup_reset_report={}), dict(host_checks=[]),
                   dict(results=raw["results"]*2), dict(run_id=1749915497),
                   dict(startup_reset_report=dict(reset_seq32=1749957828, boot_count=6, reset_cause=2,
                                                  recovery_boot=0, fault_count=0, watchdog_count=0))):
        with pytest.raises(ValueError):
            replay(dict(raw, **change), [ORIGIN, BOOT])
    for change in (dict(pending=1), dict(fault_ct=1), dict(wdg_ct=1), dict(sticky_ct=2), dict(reset="wdg"),
                   dict(boot=4), dict(wdg_late="orch"), dict(raw_sr=None), dict(fault="hard")):
        bad = retained_report(raw["run_id"], 6)
        bad["results"][0]["metrics"].update(change)
        with pytest.raises(ValueError):
            replay(bad, [ORIGIN, BOOT])
    raw["host_checks"][-1]["details"]["observed_seq32"] -= 1
    with pytest.raises(ValueError):
        replay(raw, [ORIGIN, BOOT])


class XBoard(SimulatedBoard):
    fixture = "XFixture"
    selectors = dual.NAMES
    def gate(self, stage, token):
        receipt = super().gate(stage, token)
        if stage == "x-reset":
            self.boot += 1
            self.seq = 0
            self.pos = [0, 0]
            self.log.clear()
            if self.fault in ("missing packet", "changed history"):
                self.boot += 1
                self.log.extend([ORIGIN.replace("boot=6", f"boot={self.boot}").replace("prior=5", f"prior={self.boot-1}"),
                                 BOOT.replace("boot=6", f"boot={self.boot}")])
                return receipt
            csr = "20000000" if self.fault == "watchdog" else "04000000"
            self.log.append(f"[YFixture] boot={self.boot} csr={csr} prior=0 prior_csr=00000000")
        return receipt

    def write(self, descriptor, data):
        reader = dual.wire.FrameReader()
        records = []
        for b in data:
            frame = reader.feed(b)
            if frame is None:
                continue
            op, seq8 = frame[:2]
            tags = dual.wire.parse_tlvs(frame[2:])
            seq = dual.wire._tlv_u32(tags, dual.wire.TAG_SEQ32)
            if op == dual.wire.CMD_HELLO:
                self.log.append(f"[{self.fixture}] hello={seq} boot={self.boot} inputs=0")
                self.queue.extend(dual.wire.build_control(dual.wire.CMD_HELLO_ACK, seq8, seq))
                self.status(0, 0, 0, 0, 0, 0)
            elif op == dual.driver.PAUSE:
                self.commands.append(("pause",))
            else:
                assert seq8 == (seq & 255) and seq == self.seq + 1
                self.seq = seq
                args = tuple(int.from_bytes(tags[k], "little") for k in (1, 2, 3))
                records.append((op, seq, args))
                ack = dual.wire.build_control(dual.wire.CMD_QUEUE_ACK, seq8, seq,
                                              tlv(dual.wire.TAG_ACK_RESULT, dual.wire.ACK_RESULT_ACCEPTED, 1))
                self.queue.extend(ack)
                if op == dual.wire.CMD_SELFTEST_START:
                    self.queue.extend(ack)
                    self.diag(seq, args)
        self.commands.extend(records)
        if len(records) == 3:
            self.move(records)
        elif records:
            op, seq, args = records[0]
            if op in (dual.driver.HOME_X, dual.driver.HOME_Y):
                axis = op - dual.driver.HOME_X
                self.pos[axis] = 250
                self.log.append(f"[YFixture] homed axis={axis} start=0 fine=-15000 end=250")
            self.status(seq, seq, seq, seq, 0, 0)
        return len(data)

    def diag(self, seq, args):
        assert args[:2] == (1, 0)
        sel = args[2]
        w = dual.wire
        if sel in (2754, 2755):
            self.log.append("[ZProof] config=control ok=1 ifcnt=254,4" if sel == 2754 else
                            "[ZProof] config=sensitive ok=1 ifcnt=4,6")
        elif sel == 2751:
            self.log.extend(["[DualX] pair=ok counts=254,45/4,45/4,51", "[Driver1Y] shared2208=transmitted"])
            if self.fault == "alias":
                self.log[-2] = "[DualX] pair=ok counts=254,45/4,46/4,52"
        elif sel == 2752:
            self.log.append("[DualX] armed=right right=255 left=0")
        elif sel == 2753:
            self.log.append("[DualX] armed=left right=0 left=255")
        else:
            raise AssertionError(sel)
        runid = tlv(w.TAG_RUN_ID, seq)
        def string(tag, value):
            return bytes((tag, len(value))) + value
        row = (tlv(w.TAG_TEST_ID, sel, 2) + string(w.TAG_NAME, self.selectors[sel]) +
               tlv(w.TAG_PASS, int(self.fault != "readback"), 1) +
               string(w.TAG_METRICS, b"z_holding=1" if sel == 2755 else b"drivers_disabled=1"))
        done = tlv(w.TAG_TOTAL, 1, 2) + tlv(w.TAG_PASSED, 1, 2) + tlv(w.TAG_FAILED, 0, 2) + tlv(w.TAG_ABORTED, 0, 1)
        for cmd, fields in ((w.CMD_SELFTEST_RESULT, row), (w.CMD_SELFTEST_DONE, done)):
            self.queue.extend(w.frame_payload(bytes((cmd, seq)) + runid + fields))

    def move(self, records):
        lead, (op, seq, args), tail = records
        xy = op == dual.driver.ABS_XY
        assert lead == (dual.WAIT, seq-1, (250, 0, 0)) and tail == (dual.WAIT, seq+1, (20, 0, 0))
        assert (op, args) == ((dual.driver.ABS_XY, (1450, 450, 2000)) if xy else (dual.MOVE_X, (1, 1200, 2000)))
        self.log.append(f"[DualX] dispatch={seq} depth=1 accepted={seq+1} retired={seq-1}")
        if self.fault == "no trip":
            self.status(seq+1, seq+1, seq+1, seq+1, 0, 0)
            return
        source = dual.SOURCE["left" if xy or self.fault == "crossed" else "right"]
        self.log.extend(["[DualX] inhibited xr=1 xl=1 y=1",
                         f"[Driver1Y] {source} timer-stop seq={seq} x=300 y={50 if xy else 0}",
                         f"[Driver1Y] fault={source}; position invalid; reset and re-home required"])
        self.status(seq+1, seq if self.fault == "completed" else seq-1, seq+1, seq+1, 0, 1)


class NativeBoard(XBoard):
    def diag(self, seq, args):
        if args[2] == 2751:
            self.log.append("[GantryUART] ms=3510 transfers=108 irq=119340 cycles=27504100 idle=1")
            final_z = 7 if self.fault == "pdn bridge" else 6
            self.log.append(f"[GantryUART] Z,Y,XR,XL=0,252,254,45/{final_z},2,4,51")
        super().diag(seq, args)

    def move(self, records):
        self.log.append(f"[GantryUART] motion transfers=0 irq={int(self.fault == 'busy')} idle=1")
        super().move(records)


class ZBoard(XBoard):
    fixture = "ZFixture"
    selectors = dual.ZTrial.selectors

    def status(self, *args):
        super().status(*args)
        z = sum((1 if params[0] else -1) * params[1] for op, _, params in
                (c for c in self.commands if len(c) == 3) if op == 4)
        self.queue.extend(dual.wire.frame_payload(bytes([dual.driver.STATUS]) + tlv(0x22, z)))

    def move(self, records):
        lead, primary, tail = records
        seq = primary[1]
        assert lead == (dual.WAIT, seq-1, (250, 0, 0))
        assert primary == (4, seq, (1, 800, 2000)) and tail == (4, seq+1, (0, 50, 2000))
        self.log.extend([f"[ZProof] dispatch={seq} depth=1 accepted={seq+1} retired={seq-1}",
                         f"[ZProof] stop seq={seq} edges={0 if self.fault == 'prestart' else 177} holding={int(self.fault != 'lost hold')}",
                         "[Driver1Y] fault=Z PE1 DIAG; position invalid; reset and re-home required"])
        if self.fault == "follower":
            self.log.append(f"[ZProof] dispatch={seq+1} depth=0 accepted={seq+1} retired={seq}")
        self.status(seq+1, seq+1 if self.fault == "no trip" else seq-1, seq+1, seq+1, 0, 1)


@pytest.mark.parametrize("board_class,fault", [(XBoard,f) for f in
    (None, "alias", "readback", "crossed", "no trip", "completed", "watchdog")] +
    [(ZBoard,f) for f in (None, "readback", "prestart", "lost hold", "follower", "no trip", "declined")] +
    [(NativeBoard,f) for f in (None, "pdn bridge", "busy", "missing packet", "changed history")])
def test_windows_supervisor_to_native_driver_proof(pilot, bench, monkeypatch, board_class, fault):
    board = board_class(fault)
    z = board_class is ZBoard
    native = board_class is NativeBoard
    digest = hashlib.sha256(pilot.corrected).hexdigest()
    image_name = "Z_PROOF_IMAGE" if z else "DUAL_X_IMAGE"
    if native:
        image_name = "NATIVE_GANTRY_IMAGE"
    monkeypatch.setattr(firmware.pilot_contract, image_name, digest)
    monkeypatch.setitem(pilot.worker, image_name, digest)
    monkeypatch.setitem(pilot.worker, "LC001_UART", str(pilot.port))
    pin = pilot.worker["pin_runner"]
    def prepare(*args, **kwargs):
        root = pin(*args, **kwargs)
        monkeypatch.syspath_prepend(str(root / "tools"))
        for suffix in ("", ".driver1_y_run", ".driver1_y_report", ".dual_x_run"):
            monkeypatch.delitem(sys.modules, "qualification"+suffix, raising=False)
        module = importlib.import_module("qualification.dual_x_run")
        simulate_ports(module.driver, monkeypatch, board)
        monkeypatch.setattr(module, "os", module.driver.os)
        return root
    monkeypatch.setitem(pilot.worker, "pin_runner", prepare)
    run = pilot.worker["run"]
    def hardware(command, **kwargs):
        result = run(command, **kwargs)
        if "bash" in command or "--checkpoint-reset" in command:
            key = "--out" if "--checkpoint-reset" in command else "--report"
            path = Path(command[command.index(key)+1])
            if path.parent.name in ("candidate-1", "dual-x-reset-witness"):
                raw = json.loads(path.read_bytes())
                row = next(r for r in raw["results"] if r["test_id"] == 1041)
                if path.parent.name == "candidate-1":
                    board.boot = row["metrics"]["boot"]
                    row["metrics"].update(wdg_ct=0, fault_ct=0)
                else:
                    assert "--collect-boot-reset" in command
                    row["metrics"].update(boot=board.boot, reset="pin", fault_ct=0, wdg_ct=0)
                raw["reset_report"] = None
                raw["startup_reset_report"] = dict(boot_count=board.boot, reset_seq32=raw["run_id"],
                    watchdog_count=0, fault_count=0, recovery_boot=0, reset_cause=2)
                if path.parent.name == "dual-x-reset-witness" and fault in ("missing packet", "changed history"):
                    sample = retained_report(raw["run_id"], board.boot)
                    raw.update(host_checks=sample["host_checks"], startup_reset_report=None)
                    row["metrics"] = sample["results"][0]["metrics"]
                    if fault == "changed history":
                        row["metrics"]["wdg_ct"] += 1
                path.write_text(json.dumps(raw))
            elif path.parent.name == "released-restore":
                assert board.gates[-1] == "recovery"
        return result
    monkeypatch.setitem(pilot.worker, "run", hardware)
    def confirm(db, session, token, stage):
        if stage == "recovery":
            board.gates.append(stage)
            return {"stage": stage}
        return board.gate(stage.removeprefix("driver1-"), token)
    monkeypatch.setitem(sys.modules, "service_motion", service_motion)
    monkeypatch.setattr(service_motion, "wait_for_operator", confirm)
    confirmation = contract.Z_PROOF_CONFIRMATION if z else contract.DUAL_X_CONFIRMATION
    args = ("--action", "attended-driver1", "--candidate-commit", pilot.commit, "--z-proof" if z else "--dual-x-proof",
            *(("--native-gantry",) if native else ()),
            "--attended-driver1-id", str(uuid4()), "--attended-confirmation", contract.NATIVE_GANTRY_CONFIRMATION if native else confirmation,
            "--pilot-machine-uuid", pilot.uuid, "--bench-mode", "--execute", "--pilot-expires-utc",
            (datetime.now(timezone.utc)+timedelta(minutes=40)).isoformat())
    code, _, report = pilot.attempt(*args)
    remote = report["remote_roundtrip"]
    assert remote["final_evidence_verified"] and remote["final_firmware_role"] == "released", remote.get("error")
    suite = remote["z_proof" if z else "dual_x"]
    success = fault in (None, "missing packet")
    assert (code == 0) == success, suite
    assert [s["safe_validation"]["result_count"] for s in remote["stages"]] == [30, 30]
    assert pilot.dispatched == [pilot.corrected, pilot.release]
    assert board.gates[-1] == "recovery"
    if z:
        assert board.gates == ["z-power", "recovery"]
        if fault is None:
            proof, = suite["trials"]
            assert proof["z_edges"] == 177 and proof["holding_enable"]
            assert proof["control_positions"] == [800, 0]
            assert proof["control_ifcnt"] == [254,4] and proof["arm_ifcnt"] == [4,6]
        else:
            errors = {"declined":"declined", "readback":"configuration", "no trip":"without",
                      "prestart":"moving Z DIAG", "lost hold":"moving Z DIAG", "follower":"moving Z DIAG"}
            assert errors[fault] in suite["error"], suite
            if fault in ("declined", "readback"):
                assert not any(c[0] == 4 for c in board.commands)
    elif success:
        assert board.gates == ["native-x-power" if native else "x-right-power", "x-reset", "x-left-power", "recovery"]
        if native:
            for leg in suite["trials"]:
                assert leg["native_uart"]["motion_interrupts"] == 0
                assert leg["native_uart"]["after"] == [6, 2, 4, 51]
        assert [(r["source"], r["x_edges"], r["y_edges"]) for r in suite["trials"]] == [
            (dual.SOURCE["right"], 300, 0), (dual.SOURCE["left"], 300, 50)]
        recovered = fault == "missing packet"
        assert suite["reset_witness"]["reset_path"] == ("pin_then_startup_recovery" if recovered else "pin")
        assert suite["reset_witness"]["reset_source"] == ("debug_and_safe_1041" if recovered else "startup_reset_report")
        assert suite["reset_witness"]["safe_validation"]["result_count"] == 30
        assert suite["flash_count"] == 0
    else:
        assert "x-left-power" not in board.gates
        if fault in ("alias", "readback", "pdn bridge"):
            assert not any(c[0] in (dual.MOVE_X, dual.driver.ABS_XY) for c in board.commands)
        expected = {"changed history": "watchdog history changed",
                    "pdn bridge": "write counters", "busy": "idle gantry uart",
                    "alias": "isolate", "readback": "configuration or arm", "watchdog": "reset sequence",
                    "crossed": "side-specific", "no trip": "without", "completed": "without"}
        assert expected[fault] in suite["error"].lower(), suite
    # Reconnection returns durable results. Neither flash nor motion may be replayed.
    before = (board.commands.copy(), list(pilot.dispatched))
    # The virtual Pi remaps physical /home and /dev paths into the temp directory.
    bound = pilot.last_request.copy()
    key = bound["windows_transaction_id"]
    digest = hil_digest(pilot.worker["session_grant"](bound))
    with pytest.raises(RuntimeError, match="already claimed"):
        pilot.dispatch(request=bound)
    receipt = pilot.dispatch(request=dict(action="session-status", windows_transaction_id=key))
    assert firmware.motion_receipt(receipt, key, digest, "attended-driver1")["z_proof" if z else "dual_x"] == suite
    assert before == (board.commands, pilot.dispatched)


def test_dual_x_uses_dedicated_wired_grant_and_exact_candidate():
    key = str(uuid4())
    image = hashlib.sha256((firmware.REPO_ROOT / firmware.ARTIFACT_RELATIVE_PATH).read_bytes()).hexdigest()
    assert image == contract.SIX_DRIVER_IMAGE
    assert contract.verify_motion_image(image, contract.SIX_MOTION)
    for action, grant in contract.SIX_GRANTS.items():
        assert contract.verify_six_fixture(action, image, grant)
        with pytest.raises(ValueError):
            contract.verify_six_fixture(action, contract.STALLGUARD_IMAGE, grant)
        for wrong in (contract.ATTENDED_STALLGUARD, contract.ATTENDED_2104,
                      contract.SIX_MOTION if action == "attended-2104" else contract.SIX_PRESSURE):
            with pytest.raises(ValueError):
                contract.verify_six_fixture(action, image, wrong)
    image = contract.TIMING_IMAGE
    assert contract.verify_motion_image(image, contract.ATTENDED_TIMING, timing=True)
    for phrase, timing in ((contract.ATTENDED_TIMING, True), (contract.ATTENDED_2019, False),
                           (contract.ATTENDED_STALLGUARD, False)):
        for retired in (*contract.RETIRED_TIMING_IMAGES, contract.RETIRED_STALLGUARD_IMAGE):
            with pytest.raises(ValueError):
                contract.verify_motion_image(retired, phrase, timing=timing)
    with pytest.raises(ValueError):
        contract.verify_motion_image(image, "I authorize one attended StallGuard 2097 XY timing run on LC-001 with motor power initially off", timing=True)
    with pytest.raises(ValueError):
        contract.verify_motion_image(image, "I authorize one attended StallGuard 2097 homing and XY timing run on LC-001 with motor power initially off", timing=True)
    for wrong in (contract.ATTENDED_STALLGUARD, contract.ATTENDED_2019, contract.ATTENDED_TIMING):
        with pytest.raises(ValueError):
            contract.verify_motion_image(image, wrong)
    with pytest.raises(ValueError):
        contract.verify_motion_image(contract.STALLGUARD_IMAGE, contract.ATTENDED_TIMING, timing=True)
    image = contract.STALLGUARD_IMAGE
    assert contract.driver1_images(False, True, native_gantry=True) == (contract.NATIVE_GANTRY_IMAGE,)
    assert image not in contract.driver1_images(False, True, native_gantry=True)
    assert contract.verify_motion_image(image, contract.ATTENDED_STALLGUARD)
    for wrong, phrase in ((image, contract.ATTENDED_2019), (contract.NATIVE_GANTRY_IMAGE, contract.ATTENDED_2019),
                          (contract.NATIVE_GANTRY_IMAGE, contract.ATTENDED_STALLGUARD), ("a"*64, contract.ATTENDED_STALLGUARD)):
        with pytest.raises(ValueError):
            contract.verify_motion_image(wrong, phrase)
    assert image not in contract.driver1_images(False, True)
    assert image not in contract.driver1_images(False, False, True)
    assert image not in contract.driver1_images(True, False)
    image = contract.DUAL_X_IMAGE  # Previously qualified free-space binary is still pinned independently.
    assert image not in (contract.DRIVER1_IMAGE, contract.X_SEARCH_IMAGE)
    req = dict(dual_x_proof=True, action="attended-driver1", attended_driver1_id=key, bench_mode=True,
               attended_confirmation=contract.DUAL_X_CONFIRMATION, port=contract.LC001_UART,
               machine_uuid=contract.LC001_MACHINE_UUID, pilot_target_policy=contract.LC001_WIRED_POLICY,
               released_tag="v1.3.1", operator="test", expected_commit="a"*40, windows_transaction_id=key,
               development_artifact_sha256=image, pilot_candidates=[dict(commit="a"*40, sha256=image)])
    ns = {"__name__": "offline_worker"}
    exec(firmware.REMOTE_FIRMWARE_ROUNDTRIP, ns)
    assert ns["session_grant"](req)["max_attempts"] == 1
    native = dict(req, native_gantry=True, attended_confirmation=contract.NATIVE_GANTRY_CONFIRMATION,
                  development_artifact_sha256=contract.NATIVE_GANTRY_IMAGE,
                  pilot_candidates=[dict(commit="a"*40, sha256=contract.NATIVE_GANTRY_IMAGE)])
    assert ns["session_grant"](native)["max_attempts"] == 1
    for changes in (dict(dual_x_proof=False), dict(attended_confirmation=contract.DUAL_X_CONFIRMATION),
                    dict(native_gantry=False), dict(development_artifact_sha256=image),
                    dict(x_threshold_search=True), dict(z_proof=True)):
        with pytest.raises(ValueError):
            ns["session_grant"](dict(native, **changes))
    for changes in (dict(dual_x_proof=False), dict(driver1_threshold_search=True), dict(driver1_frame_gap_edges=708),
                    dict(development_artifact_sha256=contract.DRIVER1_IMAGE), dict(socket6_sweep=True),
                    dict(attended_confirmation=contract.DRIVER1_CONFIRMATION), dict(released_tag="v1.3.4")):
        with pytest.raises(ValueError):
            ns["session_grant"](dict(req, **changes))


def test_z_grant_rejects_crossed_image_fixture_and_scope():
    key = str(uuid4())
    args = dict(attended_driver1_id=key, z_proof=True, bench_mode=True,
                attended_confirmation=contract.Z_PROOF_CONFIRMATION)
    assert contract.fixture_grant("attended-driver1", args) == key
    assert contract.driver1_images(False, False, True) == (contract.Z_PROOF_IMAGE,)
    assert contract.Z_PROOF_IMAGE not in contract.driver1_images(False, True)
    for changes in (dict(dual_x_proof=True), dict(x_threshold_search=True), dict(driver1_threshold_search=True),
                    dict(attended_confirmation=contract.DUAL_X_CONFIRMATION), dict(driver1_frame_gap_edges=800)):
        with pytest.raises(ValueError):
            contract.fixture_grant("attended-driver1", dict(args, **changes))
