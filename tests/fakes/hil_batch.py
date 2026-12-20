"""Synthetic fixtures for HIL-8B. No device, reset helper or external data access."""
from pathlib import Path
import time

from tools import firmware_safe_hil as safe, hil_pilot_contract as contract
from tools.qualification import production_service as service
from tools.qualification.hil import batch, batch_evidence as proof
from .pressure_log import diagnostic_log, peak_fixture


def safe_result(run, boot, cause, stamp):
    metrics = {1006: dict(build_epoch=stamp, version_len=len(stamp)),
               1041: dict(boot=boot),
               1007: dict(skipped_no_flash_task=1, cycles_started=0, cycles_timeout=0, ext_delta=0,
                          flash_ack_delta=0, flash_task_wake_delta=0, flash_task_done_delta=0,
                          ft_acc_delta=0, ft_ign_dis_delta=0)}
    for number, metric in safe.GATED_ACTUATION_METRICS.items():
        metrics[number] = dict(profile="SAFE", executed=0, fixture_required=1,
                               gate="safe_only", **{metric: 0})
    names = {1006: "fw_build_info", 1041: "crash_record_retained_safe"}
    rows = [{"test_id": n, "name": names.get(n, "fixture"), "pass": True, "metrics": metrics.get(n, {})}
            for n in sorted(safe.EXPECTED_TEST_IDS)]
    return dict(run_id=run, profile="SAFE", aborted=False, results=rows, cause=cause,
                crash_pending=False, watchdog=False, summary=dict(total=30, passed=30, failed=0))


def service_event(case, run):
    selector, name = service.EXPECTED[case]
    reject = selector == 1049
    metrics = dict(p_ok=1, r_ok=1)
    for i in range(2):
        for key, value in dict(n=500, age=3, gap=10, raw=1638, span=4, rej=0, flt=0).items():
            metrics[key + str(i)] = value
    if reject:
        metrics = dict(gate="production_selector")
    elif selector == 2090:
        metrics = dict(init=1, mr=3, dd=1, gc=193, cc=0x33000053, tx=4, tf=0)
    checks = {key: dict(run_id=run) for key in ("hello_ack", "goodbye_ack", "goodbye_done")}
    checks["goodbye_done"]["observed_seq32"] = run
    checks["selftest_start_ack"] = dict(run_id=run, transport_mode="queue_ack", ack_result="accepted",
                                         observed_seq32=1, seq32=1)
    if reject:
        checks["selftest_progress_watchdog"] = dict(selftest_frames_seen=2, progress_count=0)
    else:
        checks["service_result_identity"] = dict(selector=selector)
    raw = dict(profile="SAFE", run_id=run, aborted=False, startup_reset_report=None, reset_report=None,
               operator_interactions=[], summary=dict(total=1, passed=int(not reject), failed=int(reject)),
               host_checks=[{"name": k, "pass": True, "details": v} for k, v in checks.items()],
               results=[{"test_id": selector, "name": name, "pass": not reject, "metrics": metrics}])
    return dict(case=case, raw=raw, exit_code=2 if reject else 0)


class Bench:
    """Model installation state independently of the short-lived simulated peers."""

    def __init__(self):
        self.boot = 40
        self.image = batch.RELEASE[1]
        self.downloads = 0
        self.resets = 0
        self.observer = None
        self.target = "synthetic LC-001 USB 3-1"
        self.protected = "unchanged"
        self.checkout = Path(__file__).resolve().parents[2]
        self.last_contact = time.monotonic()
        self.pi_boot = "simulated-pi-boot"
        self.store = "synthetic-store"
        self.stationary = True
        self.children = 0

    def boundary(self):
        return dict(pressure="ambient", motion="stationary" if self.stationary else "unknown",
                    valves="closed", drives="idle", switches="released", clearance="clear",
                    fixture="unchanged", pending="none", fault="none",
                    children="none" if not self.children else "active", custody="exclusive")

    def contact(self):
        # Model an arriving attendance heartbeat independently of the observer.
        # A gap is terminal. Recovery checks do not depend on attendance renewal.
        now = time.monotonic()
        batch.require(0 <= now - self.last_contact < 3, "Lost simulated attendance contact")
        self.last_contact = now

    def identity(self, bound, image):
        batch.require(self.target == bound["plan"]["target"] and self.image == image
                      and self.checkout == Path(__file__).resolve().parents[2]
                      and self.pi_boot == bound["boot"] and self.store == bound["store"]
                      and self.protected == bound["protected"], "Simulated identity drift")

    def preflight(self, bound, image):
        batch.validate(bound)
        self.identity(bound, image)
        proof.check_boundary(self.boundary())

    def require_reader(self, folder):
        batch.require(self.observer == folder / "pressure-performance.log"
                      and self.observer.stat().st_size == len(self.header)
                      and self.observer.read_bytes() == self.header, "Observer lost or changed")

    def observe(self, folder, index):
        batch.require(self.observer is None, "Reader already active")
        folder.mkdir()
        self.observer = folder / "pressure-performance.log"
        self.header = b"CP2102 /dev/ttyUSB0 55\nREADY\n"
        with self.observer.open("xb") as stream:
            stream.write(self.header)
        self.reader = f"reader-{index}"
        self.ready_at = time.monotonic()

    def start(self, bound, index, *, claim=None):
        batch.require(self.observer and self.observer.read_bytes().endswith(b"READY\n"), "No reader")
        if index == 1:
            self.preflight(bound, batch.RELEASE[1])
            extra = dict(prior=self.image, readback=contract.HIL6E_V3_IMAGE, request="candidate-1")
            self.image = contract.HIL6E_V3_IMAGE
            self.downloads += 1
        else:
            self.preflight(bound, contract.HIL6E_V3_IMAGE)
            batch.require(claim["boot"] == self.boot and not self.resets, "Reset already used or wrong boot")
            self.resets += 1
            extra = dict(claim=claim, mode="synthetic application boot only")
        self.boot += 1
        self.run = run = int(batch.digest([bound["session"], index])[:7], 16) + 1
        payload = b"\x02" + b"".join(bytes([tag, width]) + bytes(width)
                                     for tag, width in contract._PASSIVE_STATUS["queue"])
        idle = {"name": "passive_startup_status", "pass": True,
                "details": dict(status_payloads=[payload.hex()], wait_us=64000, run_id=run)}
        return dict(status="passed", observer=self.reader, ready=True, approval=batch.digest(bound),
                    downloads=self.downloads, image=self.image, boot=self.boot, idle=idle,
                    safe=safe_result(run, self.boot, proof.CAUSES[index-1], contract.HIL6E_V3_STAMP), **extra)

    def recording(self, index, events):
        run = self.run
        if "raw" in events[0]:
            ids = [run, *(e["raw"]["run_id"] for e in events), run + 9]
            text = diagnostic_log(ids, passive=True)
        else:
            ids = [run, events[0]["seq"], run + 9]
            sent = [sum(e["kind"] == "status" and field in e for e in events) for field in ("cmd_depth", "P")]
            text, _ = peak_fixture(ids, startup=index == 1, sent=sent, nominal=True)
        return text.replace("begin v=2", "begin v=3").encode("ascii")

    def drain(self, index, claim, events):
        started = time.monotonic()
        data = self.recording(index, events)
        header = self.observer.read_bytes()
        batch.require(header.endswith(b"READY\n") and data.startswith(header) and len(data) <= proof.MAX_CAPTURE,
                      "Recorder mismatch or overflow")
        # Exercise the ordinary drain without pretending this measures a physical observer.
        time.sleep(max(0, 1.1 - (time.monotonic() - started)))
        with self.observer.open("ab") as stream:
            stream.write(data[len(header):])
        self.observer = None
        return dict(request=claim["request"], observer=self.reader,
                    drain_ms=int((time.monotonic() - started) * 1000), boundary=self.boundary(),
                    capture_ms=int((time.monotonic() - self.ready_at) * 1000),
                    safe=safe_result(self.run + 9, self.boot, proof.CAUSES[index-1], contract.HIL6E_V3_STAMP))

    def restore(self, bound):
        self.preflight(bound, contract.HIL6E_V3_IMAGE)
        self.downloads += 1
        self.boot += 1
        self.image = batch.RELEASE[1]
        return dict(status="passed", request="close", approval=batch.digest(bound),
                    boot=self.boot, release=batch.RELEASE.copy(), readback=self.image,
                    safe=safe_result(900, self.boot, proof.CAUSES[2], proof.RELEASE_STAMP),
                    final_status="released" if self.image == batch.RELEASE[1] else "unknown",
                    protected=self.protected, boundary=self.boundary())
