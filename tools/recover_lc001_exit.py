"""LC-001 host access recovery for one already restored HIL-8D.2 transaction.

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


ORIGINAL = "2ab4799d-9094-4016-9337-6900005361ed"
RECOVERY = str(uuid5(UUID(ORIGINAL), "verified-host-exit-v1"))
# This digest binds the complete terminal journal, including the failed
# verdict, exact bench exit error, completed requests and stage receipts.
JOURNAL = "90a3a8881d9c0bfa799fee6e4dcc8423b04315a34ae90d3ecb7a120655738be1"
RELEASED_STATE = "94a8cf52aa9d989153848e897b45f299f03bef2881b8d7e2a9dcebfd9abce317"
BOOT = "366b1a07-e671-454e-b267-540efaf224a0"
CANDIDATE = "01f542299a8d2940f933d76e3f6f6103d325d3fa"
PRODUCTION = "14ce4a976db859ed0d96baced399c195a3490c46"
HELPER = Path("/usr/local/libexec/labcraft-lc001-bench.py")
HELPER_SHA = "f507bf77ae6b1466595110af8b67df130072b423d586cac17c3b99ef999651f4"
HOME = Path("/home/labcraft")
DEV = HOME / "LabCraft_printer-dev"
PROD = HOME / "LabCraft_printer"
ROOT = HOME / ".local/share/LabCraft/LabCraft Printer/development-workflow"
CONTROL = ROOT / "hil-control"
SESSION = ROOT / "firmware-sessions" / ORIGINAL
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
    require(action in ("status", "leave"), "Unexpected bench action")
    info = HELPER.lstat()
    require(HELPER.resolve(strict=True) == HELPER and info.st_uid == 0 and not info.st_mode & 0o022
            and sha(HELPER) == HELPER_SHA, "Changed bench helper")
    result = run(["/usr/bin/sudo", "-n", "/usr/bin/python3", "-I", "-B", str(HELPER),
                  action, ORIGINAL], check=False)
    require(result.returncode == 0 and not result.stderr,
            f"Bench {action} failed: {result.stderr[-400:]!r}")
    return json.loads(result.stdout)["result"]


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
    release = report["stages"][1]
    require(state.sha256 == RELEASED_STATE == report["firmware_state_after"]["sha256"]
            and state.role == "released" and row["machine_id"] == "LC-001"
            and row["flash_transaction_id"] == ORIGINAL and row["state_revision"] == 728
            and [row["source_commit"], row["artifact_sha256"]] == RELEASE, "Changed released state")
    for key, expected in (("artifact", release["artifact_sha256"]), ("flash_evidence", release["log_sha256"]),
                          ("safe_evidence", release["collector_evidence"]["sha256"])):
        path = Path(row[key + "_path"])
        require(path.resolve(strict=True) == path and SESSION in path.parents
                and sha(path) == row[key + "_sha256"] == expected, "Changed release evidence")
    safe = validate(Path(row["safe_evidence_path"]))
    require(safe["result_count"] == 30 and safe["report_sha256"] == row["safe_evidence_sha256"]
            and safe["run_id"] == release["safe_validation"]["run_id"], "Released SAFE differs")


def verify_parent(hil, db, receipt, *, owner=False):
    require(hil.hil_digest(receipt) == JOURNAL and receipt["session_id"] == ORIGINAL
            and receipt["state"] == "recovery-required" and receipt["boot_id"] == BOOT
            and not receipt["close_requested"], "Original receipt differs")
    report = receipt["report"]
    require(report["status"] == "failed" and report["final_evidence_verified"] is True
            and report["final_firmware_role"] == "released"
            and "Device holder or failed fuser inventory" in report["bench_exit_error"]
            and report["postflight"]["processes"] == []
            and report["preflight"]["workflow_config_canonical_sha256"] == CONFIG_SHA
            and sha(SESSION / "roundtrip.json") == report["report_sha256"], "Original closure is unverified")
    pending = [(ORIGINAL, "recovery-required", hil.hil_digest(binding()))]
    if owner:
        pending.append((RECOVERY, "open", pending[0][2]))
    require(db.execute("SELECT id,state,recovery FROM sessions WHERE state NOT IN ('closed','reconciled') "
                       "ORDER BY rowid").fetchall() == pending, "Different recovery or outstanding work")
    rows = db.execute("SELECT id,kind,state,receipt FROM requests WHERE session=? ORDER BY rowid",
                      (ORIGINAL,)).fetchall()
    require([r[:3] for r in rows] == [("candidate-1", "candidate", "complete"), ("close", "restore", "complete")],
            "Incomplete download journal")
    for row, stage in zip(rows, report["stages"], strict=True):
        saved = json.loads(row[3])
        require(saved == {k: v for k, v in stage.items() if k != "source_commit"}
                and saved["status"] == "passed" and saved["safe_validation"]["result_count"] == 30,
                "Stage receipt changed")
    require(db.execute("SELECT step,state FROM inhibited_work_v1 WHERE session=? ORDER BY rowid",
                       (ORIGINAL,)).fetchall() == [("item-1", "complete"), ("reset-only", "spent")],
            "Different passive work")
    require(db.execute("SELECT request,used,strict,serial,usb_path,sha FROM dfu_permits WHERE session=? "
                       "ORDER BY rowid", (ORIGINAL,)).fetchall() ==
            [(s, 1, 1, "STM32FxSTM32", "3-1", stage["artifact_sha256"])
             for s, stage in zip(("candidate-1", "close"), report["stages"])], "Incomplete target proof")
    require(db.execute("SELECT request,expected,observed,devnum,refusal FROM lc001_readbacks WHERE session=? "
                       "ORDER BY rowid", (ORIGINAL,)).fetchall() ==
            [(s, rom["predecessor_sha256"], rom["predecessor_sha256"], rom["devnum"], None)
             for s, rom in zip(("candidate-1", "close"), (r["rom_identity"] for r in report["stages"]))],
            "Target readback differs")
    return report


def inspect(hil, db, load_state, validate, *, owner=False):
    machine(hil)
    receipt = hil.hil_lookup(CONTROL, ORIGINAL)
    report = verify_parent(hil, db, receipt, owner=owner)
    release_proof(report, load_state(ROOT / "firmware-state.json"), validate)
    require(bench("status") == report["bench_entry"]["result"], "Reservation or access changed")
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
    sys.path.insert(0, str(DEV / "tools"))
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
