"""Disposable D04 owner rehearsal. No Pi entry point, permit, reset or device access."""

from dataclasses import asdict
from pathlib import Path
from tempfile import mkdtemp
from time import monotonic
from uuid import uuid4

from tools import hil_pilot_contract as contract, pi_hil_session as hil
from . import batch, batch_evidence, d04_session, exit_evidence
from .batch import require

SOURCE = "simulated-d04-v1"


def verify(grant, result, recording):
    """Check the mock receipts and the raw app and recorder observations together."""
    require(result["source"] == grant["source"] == SOURCE and result["session"] == grant["session"]
            and result["binding"] == hil.hil_digest(grant) and result["admitted"] is False,
            "Wrong simulated owner")
    route, events, reopened, pressure = recording
    geometry = grant["geometry"]
    require(hil.hil_digest([route.seat, route.plate.targets, route.plate.approach[-1]]) ==
            hil.hil_digest([geometry["slot"], geometry["targets"], geometry["pause"]]),
            "Route differs from the reviewed geometry")
    candidate, = grant["candidates"]
    require(candidate == list(exit_evidence.BUILD) and grant["max_attempts"] == 1
            and grant["restore_on_close"] is True and grant["release"] == batch.RELEASE,
            "Wrong image or session scope")
    contract.check_option_samples(result["option"])
    boot = result["boot"]
    require(type(boot) is int and boot > 0 and boot == pressure["boot"] and
            [result["entry"]["run_id"], route.recipe.hello, result["closing"]["run_id"]] == list(pressure["runs"])
            and len(set(pressure["runs"])) == 3, "Unmatched SAFE and recorder sessions")
    for key in ("entry", "closing"):
        batch_evidence.check_safe(result[key], boot, candidate[1], "simulated-install")
    recovery = result["recovery"]
    require(recovery["release"] == batch.RELEASE and recovery["verified"] is True
            and result["clearance"] == "clear", "Unverified release")
    batch_evidence.check_safe(recovery["safe"], boot+1, batch_evidence.RELEASE_STAMP, "simulated-restore")
    return d04_session.assess(*recording)


class Rehearsal:
    """Use the shared journal with a single synthetic candidate and no DFU access."""

    def __init__(self, geometry, *, clock=monotonic):
        self.folder = Path(mkdtemp(prefix="d04-rehearsal-")).resolve()
        self.clock = clock
        self.grant = dict(source=SOURCE, session=str(uuid4()), geometry=asdict(geometry),
                          candidates=[list(exit_evidence.BUILD)], release=list(batch.RELEASE),
                          max_attempts=1, restore_on_close=True)
        self.recording = self.analysis = None

    def service(self, owner, bench, result, watch):
        app = bench.exercise(watch)
        watch()
        result["closing"], pressure = bench.capture()
        self.recording = (*app, pressure)
        batch_evidence.check_safe(result["closing"], result["boot"], exit_evidence.BUILD[1], "simulated-install")
        watch()

    def clear_for_restore(self, owner, bench, result):
        return bench.safe_to_reset()

    def run(self, bench):
        grant = self.grant
        result = dict(source=SOURCE, session=grant["session"], binding=hil.hil_digest(grant),
                      admitted=False, status="failed", clearance="clear", stop=None,
                      recovery=dict(status="not required", verified=False))
        with hil.PiHilSession.open(self.folder, grant["session"], grant, boot="mock-host", clock=self.clock,
                                   duration=batch.MAXIMUM, reserve=batch.RECOVERY,
                                   recovery_binding={"release": grant["release"]}) as owner:
            def watch():
                require(not owner.closing() and result["binding"] == hil.hil_digest(grant),
                        "Session closed, changed or recovery time reserved")
                bench.watch(result["boot"])

            def install():
                result["option"] = bench.options()
                contract.check_option_samples(result["option"])
                require(not owner.closing(), "Stopped before installation")
                return bench.install()

            attempted = False
            try:
                bench.preflight(grant)
                exit_evidence.check_image(bench.image)
                require(not owner.closing(), "Session already closing")
                attempted = True
                installed = owner.execute("candidate-1", "candidate", grant["candidates"][0], install,
                                          timeout_s=batch.INSTALL)
                result.update(boot=installed["boot"], entry=installed["entry"])
                boot = result["boot"]
                watch()
                batch_evidence.check_safe(result["entry"], boot, exit_evidence.BUILD[1], "simulated-install")
                self.service(owner, bench, result, watch)
            except (Exception, KeyboardInterrupt) as exc:
                result["stop"] = f"{type(exc).__name__}: {exc}"
            finally:
                verified = not attempted
                try:
                    # End ownership of the fake app before considering any reset.
                    # A rack interruption cannot be resolved by a fresh connection.
                    if attempted:
                        result["clearance"] = "unconfirmed"
                    bench.quiesce(result["stop"])
                    if attempted:
                        require(self.clear_for_restore(owner, bench, result) is True,
                                "Stop for operator inspection before reset")
                        result["clearance"] = "clear"
                        recovery = owner.execute("close", "restore", grant["release"], bench.restore,
                                                 timeout_s=batch.RESTORE)
                        require(recovery["release"] == batch.RELEASE, "Wrong restored image")
                        batch_evidence.check_safe(recovery["safe"], bench.boot,
                                                  batch_evidence.RELEASE_STAMP, "simulated-restore")
                        bench.postflight(grant)
                        require(self.clock() <= owner.expires, "Recovery overran session")
                        verified = True
                        result["recovery"] = dict(recovery, status="restored", verified=True)
                except (Exception, KeyboardInterrupt) as exc:
                    verified = False
                    result["recovery"] = dict(status="blocked", verified=False, error=str(exc))
                    result["stop"] = result["stop"] or str(exc)
                if not result["stop"]:
                    try:
                        require(not owner.conn.execute("SELECT close_requested FROM sessions WHERE id=?",
                                                       (owner.id,)).fetchone()[0], "Session revoked")
                        self.analysis = verify(grant, result, self.recording)
                        result["status"] = "passed"
                    except Exception as exc:
                        result["stop"] = f"Replay failed: {exc}"
                owner.finish(result, verified=verified)
        return hil.hil_lookup(self.folder, grant["session"])
