"""LC-001 host access recovery for one cancelled D04 setup with no device work.

Run the published bytes on the original Pi through isolated Python on stdin.
No checkout switch, firmware request, device open or GPIO operation.
"""
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
from uuid import UUID, uuid5


ORIGINAL = "965ec53e-fb75-44fc-a491-cdfeaaf5b43d"
RECOVERY = str(uuid5(UUID(ORIGINAL), "verified-host-exit-v1"))
# This digest binds the complete terminal journal, including the failed
# verdict, exact bench exit error, empty request list and cancellation.
JOURNAL = "00f71f144ea70c346b297a672ca46cf3e7761a4d29eb9400c225e39d466776c8"
RELEASED_STATE = "65eabcf43cce24c46ad179c432ae0a503bbd4a0a202e6f7ef8d7ff2fe9c5181c"
BOOT = "366b1a07-e671-454e-b267-540efaf224a0"
CANDIDATE = "5b459cef90b49d8ac761951ab07c1931d57eb3d5"
PRODUCTION = "14ce4a976db859ed0d96baced399c195a3490c46"
HELPER = Path("/usr/local/libexec/labcraft-lc001-bench.py")
HELPER_SHA = "8840ee2820ea075bfeb957250986cfdec4c115409367fd5f70d8ff0adec32f8f"
HOME = Path("/home/labcraft")
DEV = HOME / "LabCraft_printer-dev"
PROD = HOME / "LabCraft_printer"
ROOT = HOME / ".local/share/LabCraft/LabCraft Printer/development-workflow"
CONTROL = ROOT / "hil-control"
SESSION = ROOT / "firmware-sessions" / ORIGINAL
INSTALLED = "0dd92a58-91a0-4c4c-840e-cf93c5fcac60"
SNAPSHOT = "b0d3f80501ee26ed590526604d21803fe6f75307b4f926f37724c007e18233ee"
CONFIG = HOME / ".config/LabCraft/development_workflow.json"
CONFIG_SHA = "51552307fc74dfa92bc9cfe3da672cd5475a2910af7cce3de033265a1ed7454f"
MACHINE = "29e9ecec-9fed-48e4-be7d-69d8e40bdea7"
RELEASE = ["7349a5492f096c2537ecc07a632016c1b625fbb9",
           "ff40b46ff1a3273d6996bfafda04fea0f5971feac3563eef0468a900fc08fb45"]
NODES = ["/dev/ttyAMA0", "/dev/gpiochip0", *(f"/dev/gpiomem{i}" for i in range(5))]


def require(condition, message):
    if not condition:
        raise ValueError(message)


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read(path):
    return json.loads(path.read_bytes())


def run(argv, *, cwd=None, check=True):
    return subprocess.run(argv, cwd=cwd, stdin=subprocess.DEVNULL, capture_output=True,
                          check=check, timeout=90, env=dict(os.environ, GIT_OPTIONAL_LOCKS="0"))


def checkout(repo, expected, branch):
    def git(*args):
        return run(["/usr/bin/git", *args], cwd=repo).stdout.decode().strip()
    require(repo.resolve(strict=True) == repo and git("rev-parse", "HEAD") == expected
            and git("branch", "--show-current") == branch
            and not git("status", "--porcelain=v1", "--untracked-files=all"), "Unexpected checkout")


def bench(action):
    require(action == "leave", "Unexpected bench action")
    info = HELPER.lstat()
    require(HELPER.resolve(strict=True) == HELPER and info.st_uid == 0 and not info.st_mode & 0o022
            and sha(HELPER) == HELPER_SHA, "Changed bench helper")
    result = run(["/usr/bin/sudo", "-n", "/usr/bin/python3", "-I", "-B", str(HELPER),
                  action, ORIGINAL], check=False)
    require(result.returncode == 0 and not result.stderr,
            f"Bench {action} failed: {result.stderr[-400:]!r}")
    return json.loads(result.stdout)["result"]


def reservation():
    # The first leave restored the device modes before the busy unmount.
    # Verify the exact root snapshot and its remaining mount directly.
    raw = run(["/usr/bin/sudo", "-n", "/usr/bin/cat", "/var/lib/labcraft-lc001-bench/active"]).stdout
    require(hashlib.sha256(raw).hexdigest() == SNAPSHOT and json.loads(raw)["reservation"] == ORIGINAL,
            "Changed host snapshot")
    view = run(["/usr/bin/findmnt", "-rn", "-M", str(PROD), "-o", "SOURCE,FSTYPE,OPTIONS"]).stdout.split()
    require(len(view) == 3 and view[:2] == [b"labcraft-lc001-bench", b"overlay"]
            and b"ro" in view[2].split(b","), "Unexpected protected mount")
    scan = run(["/usr/bin/sudo", "-n", "/usr/bin/fuser", "-mM", str(PROD)], check=False)
    require(scan.returncode == 1 and not scan.stdout and not scan.stderr, "Protected checkout still busy")
    return SNAPSHOT


def devices_free():
    holders = run(["/usr/bin/sudo", "-n", "/usr/bin/fuser", *NODES, "/dev/ttyUSB0"], check=False)
    require(holders.returncode == 1 and not holders.stdout and not holders.stderr,
            "Device in use or incomplete holder inventory")


def binding():
    return dict(production_repo=str(PROD), port=NODES[0], firmware_state_path=str(ROOT / "firmware-state.json"),
                released_tag="v1.3.1", machine_uuid=MACHINE, workflow_config_canonical_sha256=CONFIG_SHA,
                release=RELEASE)


def machine(hil):
    require(Path("/proc/sys/kernel/random/boot_id").read_text().strip() == BOOT, "Different Pi boot")
    checkout(DEV, CANDIDATE, "")
    checkout(PROD, PRODUCTION, "protected-update-rc5")
    config = read(CONFIG)
    require(hil.hil_digest(config) == CONFIG_SHA, "Workflow changed")
    store = Path(config["development_machine_data_root"])
    require(read(store / "development_store.json")["store_id"] == config["development_store_id"],
            "Incorrect machine store")
    for path in (store / "active_machine.json", store / "machines" / MACHINE / "metadata/machine_identity.json"):
        row = read(path)
        require((row["machine_id"], row["machine_uuid"]) == ("LC-001", MACHINE), "Wrong printer")


def release_proof(report, state, validate):
    row = state.payload
    require(state.sha256 == RELEASED_STATE == report["unchanged_release_sha256"]
            and state.role == "released" and row["machine_id"] == "LC-001"
            and row["flash_transaction_id"] == INSTALLED and row["state_revision"] == 796
            and [row["source_commit"], row["artifact_sha256"]] == RELEASE, "Changed released state")
    for key in ("artifact", "flash_evidence", "safe_evidence"):
        path = Path(row[key + "_path"])
        require(path.resolve(strict=True) == path and SESSION.parent / INSTALLED in path.parents
                and sha(path) == row[key + "_sha256"], "Changed release evidence")
    safe = validate(Path(row["safe_evidence_path"]))
    require(safe["result_count"] == 30 and safe["report_sha256"] == row["safe_evidence_sha256"],
            "Released SAFE differs")


def verify_parent(hil, db, receipt, *, owner=False):
    require(hil.hil_digest(receipt) == JOURNAL and receipt["session_id"] == ORIGINAL
            and receipt["state"] == "recovery-required" and receipt["boot_id"] == BOOT
            and not receipt["close_requested"], "Original receipt differs")
    report = receipt["report"]
    item = report["attended_d04"]
    require(report["status"] == item["status"] == "failed" and not receipt["requests"]
            and report["action"] == "attended-d04" and report["transaction_id"] == ORIGINAL
            and item["setup_cancelled"] == receipt["request_digest"] and item["clearance"] == "clear"
            and not item["item"] and not item["flash_count"] and "work_grant" not in item
            and report["stages"] == [] and not report.get("firmware_state_transitions")
            and report["firmware_state_before"] == report["firmware_state_after"]
            and report["firmware_state_after"]["sha256"] == RELEASED_STATE
            and report["final_firmware_role"] == "released"
            and "umount: /home/labcraft/LabCraft_printer: target is busy" in report["bench_exit_error"]
            and report["postflight"]["processes"] == []
            and report["preflight"]["workflow_config_canonical_sha256"] == CONFIG_SHA
            and sha(SESSION / "roundtrip.json") == report["report_sha256"], "Unverified cancellation")
    pending = [(ORIGINAL, "recovery-required", hil.hil_digest(binding()))]
    if owner:
        pending.append((RECOVERY, "open", pending[0][2]))
    require(db.execute("SELECT id,state,recovery FROM sessions WHERE state NOT IN ('closed','reconciled') "
                       "ORDER BY rowid").fetchall() == pending, "Different recovery or outstanding work")
    from tools.hil_pilot_contract import _water_no_work
    _water_no_work(db, ORIGINAL)
    latest = db.execute("SELECT id FROM sessions ORDER BY rowid DESC LIMIT ?", (len(pending),)).fetchall()
    require(latest == [(p[0],) for p in reversed(pending)], "Later session")
    require(not db.execute("SELECT 1 FROM requests WHERE session=?", (RECOVERY,)).fetchone(),
            "Unexpected recovery request")
    return report


def inspect(hil, db, load_state, validate, *, owner=False):
    machine(hil)
    receipt = hil.hil_lookup(CONTROL, ORIGINAL)
    report = verify_parent(hil, db, receipt, owner=owner)
    release_proof(report, load_state(ROOT / "firmware-state.json"), validate)
    require(reservation() == SNAPSHOT, "Reservation or access changed")
    devices_free()
    return dict(original=ORIGINAL, journal=JOURNAL, released=RELEASED_STATE, pi_boot=BOOT,
                expiry=receipt["expires_at_boottime_s"], reservation_verified=True)


def recover(hil, load_state, validate, proof):
    # Use the existing release-recovery owner. It has no candidate or close
    # requests. Keep the exclusive machine lock through the installed helper.
    grant = dict(scope="verify-existing-release-and-leave", proof=proof,
                 candidates=[], max_attempts=0, restore_on_close=False)
    require(proof["expiry"] - hil.hil_clock() > 180, "Original session window too short")
    with hil.PiHilSession.open(CONTROL, RECOVERY, grant, boot=BOOT, clock=hil.hil_clock, duration=180,
                               reserve=90, recovery_binding=binding(), recovery_only=True) as owner:
        report = dict(recovery=RECOVERY, original=ORIGINAL, scope=grant["scope"], status="failed",
                      firmware_requests=0, access_restored=False)
        try:
            require(owner.previous_sessions == [ORIGINAL], "Unexpected predecessor")
            verified = inspect(hil, owner.conn, load_state, validate, owner=True)
            require(verified == proof and hil.hil_clock() + 90 < owner.expires, "Recheck differed or expired")
        except Exception as error:
            # No release claim and no access change. The parent remains blocked.
            owner.finish(dict(report, error=str(error)), verified=True)
            raise
        # As in firmware_session(), reconcile the proven release under the
        # machine lock before the helper checks the journal in its own process.
        report.update(status="passed", final_firmware_role="released", final_evidence_verified=True,
                      proof=verified, phase="release-verified")
        owner.finish(report, verified=True)
        try:
            exit_result = bench("leave")
            require(exit_result == dict(restored=True, released_state_sha256=RELEASED_STATE),
                    "Missing verified access restoration")
            machine(hil)
            release_proof(hil.hil_lookup(CONTROL, ORIGINAL)["report"],
                          load_state(ROOT / "firmware-state.json"), validate)
            devices_free()
            report.update(phase="exit-verified", access_restored=True, bench_exit=exit_result)
            owner.finish(report, verified=True)
        except Exception as error:
            owner.finish(dict(report, status="failed", error=str(error)), verified=False)
            raise
        return report


def main(args):
    import grp
    require(args in (["--inspect"], ["--restore-access", ORIGINAL]), "Unknown action or session")
    require(os.geteuid() == 1000 and os.getegid() == grp.getgrnam("labcraft-hil").gr_gid
            and sys.flags.isolated and sys.dont_write_bytecode, "Wrong observer environment")
    checkout(DEV, CANDIDATE, "")
    sys.path[:0] = [str(DEV), str(DEV / "tools")]
    import pi_hil_session as hil
    from firmware_state import load_state
    from firmware_safe_hil import load_and_validate_safe_report as validate
    require(hil.hil_control_root() == CONTROL, "Unexpected control root")
    with hil.hil_machine_lock(CONTROL), closing(sqlite3.connect(
            (CONTROL / "sessions.sqlite").as_uri() + "?mode=ro", uri=True)) as db:
        proof = inspect(hil, db, load_state, validate)
    result = proof if args == ["--inspect"] else recover(hil, load_state, validate, proof)
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    main(sys.argv[1:])
