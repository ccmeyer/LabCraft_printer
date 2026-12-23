"""Root-owned LC-001 bench controls. No command opens a printer device for I/O."""

import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import time
from uuid import UUID


MACHINE_ID = "6f5bb9fe93054c448cb6a0a7c31cfcbd"
PROD = Path("/home/labcraft/LabCraft_printer")
ENTRY_DIRS = ("FreeRTOS-interface", "tools")
ENTRY_FILES = ("FreeRTOS-interface/App.py", "tools/update_and_restart.py", "FreeRTOS-interface/dfu_update.py")
GROUP = "labcraft-hil"
HELPER = Path("/usr/local/libexec/labcraft-lc001-bench.py")
STATE = Path("/var/lib/labcraft-lc001-bench")
ACTIVE = STATE / "active"
RUNTIME = Path("/run/labcraft-lc001-bench")
MERGED = RUNTIME / "view"
SOURCE = "labcraft-lc001-bench"
RULE = Path("/etc/udev/rules.d/72-labcraft-lc001-bench.rules")
SEAT_RULE = Path("/etc/udev/rules.d/71-labcraft-lc001-bench-seat.rules")
SEAT = "seat-lc001-hil"
UNIT = Path("/etc/systemd/system/labcraft-lc001-bench.service")
UART = Path("/dev/ttyAMA0")
CHIP = Path("/dev/gpiochip0")
NODES = (UART, CHIP, *(Path(f"/dev/gpiomem{i}") for i in range(5)))
EXPORTS = (Path("/sys/class/gpio/export"), Path("/sys/class/gpio/unexport"))
RULE_TEXT = f'''# Applies only while the LC-001 bench owns the hardware.
TEST!="{ACTIVE}", GOTO="lc001_bench_end"
SUBSYSTEM=="tty", KERNEL=="ttyAMA0", OWNER:="root", GROUP:="{GROUP}", MODE:="0660", TAG-="uaccess"
KERNEL=="gpiochip0|gpiomem[0-4]", OWNER:="root", GROUP:="{GROUP}", MODE:="0660", TAG-="uaccess"
SUBSYSTEM=="usb", ENV{{DEVTYPE}}=="usb_device", ATTR{{idVendor}}=="0483", ATTR{{idProduct}}=="df11", OWNER:="root", GROUP:="{GROUP}", MODE:="0660", TAG-="uaccess"
LABEL="lc001_bench_end"
'''
SEAT_TEXT = f'''# The seat ACL builtin can be queued even after a tag is removed.
TEST!="{ACTIVE}", ENV{{ID_SEAT}}=="{SEAT}", ENV{{ID_SEAT}}=""
TEST=="{ACTIVE}", SUBSYSTEM=="gpio", KERNEL=="gpiochip0", ENV{{ID_SEAT}}="{SEAT}"
TEST=="{ACTIVE}", SUBSYSTEM=="usb", ENV{{DEVTYPE}}=="usb_device", ATTR{{idVendor}}=="0483", ATTR{{idProduct}}=="df11", ENV{{ID_SEAT}}="{SEAT}"
'''
UNIT_TEXT = f'''[Unit]
Description=Reapply outstanding LC-001 bench restrictions on boot
After=local-fs.target systemd-udev-trigger.service
Before=systemd-user-sessions.service display-manager.service
ConditionPathExists={ACTIVE}

[Service]
Type=oneshot
ExecStart=/usr/bin/python3 -I -B {HELPER} resume

[Install]
WantedBy=multi-user.target
'''


def call(*args, check=True, data=None):
    result = subprocess.run(list(map(str, args)), capture_output=True, text=True, input=data, timeout=20)
    if check and result.returncode:
        raise RuntimeError(f"{args[0]} failed ({result.returncode}): {result.stderr.strip()}")
    return result


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def group_id():
    import grp
    import pwd
    group = grp.getgrnam(GROUP)
    require(not group.gr_mem and not any(u.pw_gid == group.gr_gid for u in pwd.getpwall()),
            "Bench group must have no login members")
    return group.gr_gid


def node_policy(info, gid):
    return stat.S_ISCHR(info.st_mode) and (info.st_uid, info.st_gid, stat.S_IMODE(info.st_mode)) == (0, gid, 0o660)


def rom_node(sys_device):
    numbers = [(sys_device / key).read_text().strip() for key in ("busnum", "devnum")]
    require(all(n.isascii() and n.isdecimal() and 1 <= int(n) <= 999 for n in numbers), "Invalid USB device numbers")
    return Path("/dev/bus/usb") / f"{int(numbers[0]):03d}" / f"{int(numbers[1]):03d}"


def verify_node(path, gid):
    require(node_policy(path.lstat(), gid) and "system.posix_acl_access" not in os.listxattr(path),
            f"Device owner, group, mode or ACL differs: {path}")


def verify_download_node(entry):
    # Admission is repeated on the actual usbfs node after each ROM enumeration.
    import grp
    gid = grp.getgrnam(GROUP).gr_gid
    require(os.geteuid() == 1000 and os.getegid() == gid, "DFU worker lacks its bench credential")
    call("/usr/bin/udevadm", "settle", "--timeout=5")
    path = rom_node(entry)
    verify_node(path, gid)
    verify_seat(path)
    dev = path.stat().st_rdev
    require(os.major(dev) == 189 and (entry / "dev").read_text().strip() == f"{os.major(dev)}:{os.minor(dev)}",
            "Enumerated USB identity differs from usbfs node")


def verify_seat(node):
    properties = call("/usr/bin/udevadm", "info", "-q", "property", "-n", node).stdout.splitlines()
    require(f"ID_SEAT={SEAT}" in properties and not any(s.startswith("CURRENT_TAGS=") and ":uaccess:" in s
            for s in properties), "Device is available to a desktop seat")
    seats = call("/usr/bin/loginctl", "list-seats", "--no-legend", "--no-pager").stdout.split()
    if SEAT in seats:
        require(not call("/usr/bin/loginctl", "show-seat", SEAT, "-p", "ActiveSession", "--value").stdout.strip(),
                "Bench seat has an active login")


def rom_entries():
    for entry in Path("/sys/bus/usb/devices").iterdir():
        if (entry / "idVendor").is_file() and (entry / "idProduct").is_file():
            if [(entry / k).read_text().strip() for k in ("idVendor", "idProduct")] == ["0483", "df11"]:
                yield entry


def owner_view():
    p = call("findmnt", "-rn", "-M", PROD, "-o", "SOURCE,FSTYPE,OPTIONS", check=False)
    fields = p.stdout.strip().split()
    return len(fields) == 3 and fields[:2] == [SOURCE, "overlay"] and "ro" in fields[2].split(",")


def credentials(bench):
    return ["/usr/bin/setpriv", "--reuid=labcraft", f"--regid={GROUP if bench else 'labcraft'}",
            "--clear-groups" if bench else "--init-groups", "--no-new-privs"]


def probe(bench):
    # A separate process tests its effective kernel credentials. Only source files are opened.
    script = """import json,os,sys
rows = {}
for p in sys.argv[1:4]:
    try:
        with open(p, 'rb'): pass
        rows[p] = True
    except PermissionError:
        rows[p] = False
for p in sys.argv[4:]:
    rows[p] = os.access(p, os.W_OK, effective_ids=True)
print(json.dumps(rows))"""
    return json.loads(call(*credentials(bench), "/usr/bin/python3", "-I", "-B", "-c", script,
                           *(PROD / name for name in ENTRY_FILES), *NODES, *(rom_node(e) for e in rom_entries())).stdout)


def acl(path):
    return call("getfacl", "-ncp", path).stdout


def snapshot():
    result = {}
    for node in (*NODES, *EXPORTS):
        s = node.lstat()
        require(s.st_uid == 0 and (node in EXPORTS or stat.S_ISCHR(s.st_mode)), f"Unexpected device {node}")
        result[str(node)] = [s.st_gid, stat.S_IMODE(s.st_mode), acl(node)]
    return result


def check_holders():
    require(not list(rom_entries()), "Existing STM32 ROM needs attended reconciliation")
    ports = call("fuser", *NODES, check=False)
    if ports.returncode != 1 or (ports.stdout + ports.stderr).strip():
        # fuser separates the PID stream from the device labels. Report both
        # sets without inventing a mapping or exporting privileged diagnostics.
        pids = [int(token) for token in ports.stdout.split() if re.fullmatch(r"[1-9][0-9]{0,9}", token)]
        nodes = [node.as_posix() for node in NODES if node.as_posix() + ":" in ports.stderr]
        raise RuntimeError(
            f"Device holder or failed fuser inventory (exit={ports.returncode}, "
            f"pids={pids[:16]}, pid_count={len(pids)}, nodes={nodes}, "
            f"stdout_chars={len(ports.stdout)}, stderr_chars={len(ports.stderr)}, "
            f"permission_denied={'Permission denied' in ports.stderr})"
        )
    lines = Path("/sys/kernel/debug/gpio").read_text()
    for n in (23, 24):
        require(re.search(rf"\(GPIO{n}\s*\)\s*$", lines, re.MULTILINE), f"GPIO{n} is occupied or unknown")
    for proc in Path("/proc").glob("[0-9]*"):
        try:
            if proc.stat().st_uid != 1000:
                continue
            require(os.path.samestat(PROD.stat(), (proc / "root" / PROD.relative_to("/")).stat()),
                    f"Different checkout mount in PID {proc.name}")
            args = (proc / "cmdline").read_bytes().split(b"\0")
            names = {os.path.basename(os.fsdecode(a)) for a in args}
            require(not names.intersection({"App.py", "update_and_restart.py", "dfu_update.py", "dfu-util",
                                             "flash_and_test.sh", "run_selftest.py"}), f"Existing writer PID {proc.name}")
            for fd in (proc / "cwd", *(proc / "fd").iterdir()):
                try:
                    dest = Path(os.readlink(fd))
                    require(dest != PROD and PROD not in dest.parents, f"Existing checkout handle PID {proc.name}")
                except FileNotFoundError:
                    pass
        except FileNotFoundError:
            continue


def release_proof(reservation=None, *, original_view=False):
    if original_view and owner_view():
        # Validate rollback against the underlying release even if the temporary
        # view itself is broken. Only this short-lived verifier sees the unmount.
        return call("unshare", "--mount", "--propagation", "private", "/usr/bin/python3",
                    "-I", "-B", HELPER, "release-proof", reservation).stdout.strip()
    # Read user-controlled receipts and import project validators only after dropping root.
    checker = """import hashlib,json,pathlib,sys
from contextlib import closing
import sqlite3
from pathlib import Path
sys.path.insert(0,'/home/labcraft/LabCraft_printer-dev/tools')
from firmware_safe_hil import load_and_validate_safe_report
from firmware_state import load_state
root=Path('/home/labcraft/.local/share/LabCraft/LabCraft Printer/development-workflow')
state=load_state(root/'firmware-state.json')
row=state.payload
if (state.role,row['machine_id'],row['source_commit'],row['artifact_sha256']) != (
    'released','LC-001','7349a5492f096c2537ecc07a632016c1b625fbb9',
    'ff40b46ff1a3273d6996bfafda04fea0f5971feac3563eef0468a900fc08fb45'):
    raise ValueError('Exact released LC-001 evidence required')
for key in ('artifact','safe_evidence','flash_evidence'):
    if hashlib.sha256(Path(row[key+'_path']).read_bytes()).hexdigest() != row[key+'_sha256']:
        raise ValueError('Release evidence changed: '+key)
load_and_validate_safe_report(Path(row['safe_evidence_path']))
db=root/'hil-control/sessions.sqlite'
if sys.argv[1] and db.is_file():
    with closing(sqlite3.connect(db.as_uri()+'?mode=ro',uri=True)) as conn:
        pending=conn.execute("SELECT id,state FROM sessions WHERE state NOT IN ('closed','reconciled')").fetchall()
        for key,status in pending:
            unused=not conn.execute("SELECT 1 FROM requests WHERE session=?",(key,)).fetchone()
            if key==sys.argv[1] and (status=='closing' or (status=='open' and unused)):
                continue
            raise ValueError('HIL session or recovery is outstanding')
print(state.sha256)"""
    return call(*credentials(True), "/usr/bin/python3", "-I", "-B", "-c", checker, reservation or "").stdout.strip()


def prepare_upper(upper, original):
    # OverlayFS exposes the upper directory's metadata at the mounted root.
    os.chown(upper, original.st_uid, original.st_gid)
    upper.chmod(stat.S_IMODE(original.st_mode))


def create_view(gid):
    if owner_view():
        return
    require(call("mountpoint", "-q", PROD, check=False).returncode == 32, "Unexpected production mount")
    require(PROD.resolve(strict=True) == PROD, "Unexpected production checkout path")
    RUNTIME.mkdir(mode=0o700, exist_ok=True)
    if not os.path.ismount(RUNTIME):
        call("mount", "-t", "tmpfs", SOURCE, "-o", "mode=0700,nosuid,nodev,noexec,size=8M", RUNTIME)
    for p in (MERGED, RUNTIME / "upper", RUNTIME / "work"):
        p.mkdir(mode=0o700, exist_ok=True)
    if not os.path.ismount(MERGED):
        prepare_upper(RUNTIME / "upper", PROD.stat())
        call("mount", "-t", "overlay", SOURCE, "-o",
             f"lowerdir={PROD},upperdir={RUNTIME}/upper,workdir={RUNTIME}/work,nosuid,nodev", MERGED)
        for name in ENTRY_DIRS:
            fd = os.open(MERGED / name, os.O_DIRECTORY | os.O_NOFOLLOW)
            try:
                os.fchown(fd, 0, gid)
                os.fchmod(fd, 0o750)
            finally:
                os.close(fd)
        call("mount", "-o", "remount,ro", MERGED)
    call("mount", "--bind", MERGED, PROD)
    require(owner_view(), "Read-only protected view did not mount")


def refresh_gpio_access():
    # Re-evaluate only the GPIO chip's seat metadata. No line is requested or set.
    path = call("udevadm", "info", "-q", "path", "-n", CHIP).stdout.strip()
    require(path.startswith("/devices/") and path.endswith("/gpiochip0"), "Unexpected GPIO sysfs path")
    call("udevadm", "trigger", "--action=change", "--settle", "/sys" + path)


def restrict(gid):
    create_view(gid)
    refresh_gpio_access()
    for node in NODES:
        call("setfacl", "-b", node)
        os.chown(node, 0, gid)
        node.chmod(0o660)
    for node in EXPORTS:
        node.chmod(0o200)


def attest(reservation):
    gid = group_id()
    require(ACTIVE.is_file() and owner_view(), "Bench is inactive")
    require(json.loads(ACTIVE.read_bytes())["reservation"] == reservation, "Different bench reservation")
    require(RULE.read_text() == RULE_TEXT and SEAT_RULE.read_text() == SEAT_TEXT and UNIT.read_text() == UNIT_TEXT,
            "Bench boot/device policy changed")
    verify_seat(CHIP)
    for node in (*NODES, *(rom_node(e) for e in rom_entries())):
        verify_node(node, gid)
        props = call("udevadm", "info", "-q", "property", "-n", node).stdout.splitlines()
        require(not any(s.startswith("CURRENT_TAGS=") and ":uaccess:" in s for s in props),
                f"Desktop seat can still grant access to {node}")
    for node in EXPORTS:
        require(stat.S_IMODE(node.stat().st_mode) == 0o200, "Legacy GPIO export accessible")
    standard, worker = probe(False), probe(True)
    require(not any(standard.values()) and all(worker.values()), "Ordinary or worker access differs")
    return {"normal": standard, "worker": worker, "read_only_checkout": True, "boot_id": boot()}


def boot():
    return Path("/proc/sys/kernel/random/boot_id").read_text().strip()


def provision():
    group_id()
    STATE.mkdir(mode=0o700, exist_ok=True)
    for dest, content in ((RULE, RULE_TEXT), (SEAT_RULE, SEAT_TEXT), (UNIT, UNIT_TEXT)):
        if dest.exists():
            require(dest.read_text() == content, f"Existing policy differs: {dest}")
        else:
            with dest.open("x") as stream:
                stream.write(content)
    call("udevadm", "control", "--reload-rules")
    call("systemctl", "daemon-reload")
    call("systemctl", "enable", UNIT.name)


def enter(reservation):
    require(not ACTIVE.exists(), "An outstanding bench reservation needs reconciliation")
    require(RULE.read_text() == RULE_TEXT and SEAT_RULE.read_text() == SEAT_TEXT and UNIT.read_text() == UNIT_TEXT and
            call("systemctl", "is-enabled", UNIT.name).stdout.strip() == "enabled", "Boot/device policy is unavailable")
    check_holders()
    release_proof()
    before = snapshot()
    with ACTIVE.open("x") as stream:
        json.dump({"reservation": reservation, "devices": before}, stream)
        stream.flush()
        os.fsync(stream.fileno())
    dfd = os.open(STATE, os.O_DIRECTORY)
    try:
        os.fsync(dfd)
    finally:
        os.close(dfd)
    try:
        restrict(group_id())
        check_holders()
        return attest(reservation)
    except Exception:
        leave(reservation)
        raise


def leave(reservation):
    record = json.loads(ACTIVE.read_bytes())
    require(record["reservation"] == reservation, "Different bench reservation")
    before = record["devices"]
    require(set(before) == set(map(str, (*NODES, *EXPORTS))), "Bench snapshot is incomplete")
    digest = release_proof(reservation, original_view=True)
    check_holders()
    for node in (*NODES, *EXPORTS):
        gid, mode, original_acl = before[str(node)]
        os.chown(node, 0, gid)
        node.chmod(mode)
        if node in NODES:
            call("setfacl", "--set-file=-", node, data=original_acl)
    require(snapshot() == before, "Original access metadata did not restore")
    if os.path.ismount(PROD):
        require(owner_view(), "Refusing to remove a foreign mount")
        call("umount", PROD)
    if os.path.ismount(MERGED):
        call("umount", MERGED)
    if os.path.ismount(RUNTIME):
        require(call("findmnt", "-rn", "-M", RUNTIME, "-o", "SOURCE,FSTYPE").stdout.strip() ==
                SOURCE+" tmpfs", "Unexpected bench runtime mount")
        call("umount", RUNTIME)
    require(all(probe(False).values()), "Ordinary release access did not restore")
    ACTIVE.unlink()
    try:
        refresh_gpio_access()
        require(f"ID_SEAT={SEAT}" not in call("udevadm", "info", "-q", "property", "-n", CHIP).stdout.splitlines(),
                "GPIO did not return to the normal seat")
        call("setfacl", "--set-file=-", CHIP, data=before[str(CHIP)][2])
        require(snapshot() == before, "Release permissions differ after restoring seat policy")
    except Exception:
        ACTIVE.write_text(json.dumps(record))
        restrict(group_id())
        raise
    return {"restored": True, "released_state_sha256": digest}


def uart_idle(reservation):
    """Observe the reserved command UART only. The debug reader is intentionally active."""
    require(ACTIVE.is_file() and owner_view()
            and json.loads(ACTIVE.read_bytes())["reservation"] == reservation, "Missing UART reservation")
    gid = group_id()

    def identity():
        verify_node(UART, gid)
        info = UART.lstat()
        require(node_policy(info, gid), "UART policy changed")
        return [info.st_dev, info.st_ino, info.st_rdev]

    before = identity()
    result = call("fuser", UART, check=False)
    require(result.returncode == 1 and not (result.stdout + result.stderr).strip(),
            "Command UART occupied or holder inventory failed")
    require(identity() == before, "UART changed during holder inventory")
    return dict(reservation=reservation, boot_id=boot(), port=str(UART), node=before, idle=True)


def admin(action, reservation=None):
    import fcntl
    os.environ["PATH"] = "/usr/sbin:/usr/bin:/sbin:/bin"
    require(os.geteuid() == 0 and Path("/etc/machine-id").read_text().strip() == MACHINE_ID, "LC-001 root required")
    require(HELPER.resolve(strict=True) == Path(__file__).resolve() and HELPER.stat().st_uid == 0
            and not HELPER.stat().st_mode & 0o022, "Expected the root-installed helper")
    STATE.mkdir(mode=0o700, exist_ok=True)
    require(STATE.resolve() == STATE and STATE.stat().st_uid == 0 and stat.S_IMODE(STATE.stat().st_mode) == 0o700,
            "Expected a private root-owned bench state directory")
    with (STATE / "admin.lock").open("a") as gate:
        fcntl.flock(gate, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if action == "provision":
            return provision()
        if action == "resume" and ACTIVE.is_file():
            restrict(group_id())
            return attest(json.loads(ACTIVE.read_bytes())["reservation"])
        require(str(UUID(str(reservation))) == reservation, "Canonical reservation UUID required")
        if action == "enter":
            return enter(reservation)
        if action == "status":
            return attest(reservation)
        if action == "uart-idle":
            return uart_idle(reservation)
        if action == "leave":
            return leave(reservation)
        raise ValueError("Unknown or inapplicable bench operation")


if __name__ == "__main__" and sys.argv[1:2] == ["release-proof"]:
    require(os.geteuid() == 0 and os.readlink("/proc/self/ns/mnt") != os.readlink("/proc/1/ns/mnt") and
            owner_view() and Path("/etc/machine-id").read_text().strip() == MACHINE_ID, "Private LC-001 verifier required")
    require(json.loads(ACTIVE.read_bytes())["reservation"] == str(UUID(sys.argv[2])), "Reservation changed")
    require(call("findmnt", "-rn", "-M", PROD, "-o", "PROPAGATION").stdout.strip() == "private",
            "Verifier mount must be private")
    call("umount", PROD)
    print(release_proof(sys.argv[2]))
elif __name__ == "__main__":
    start = time.monotonic_ns()
    result = admin(*sys.argv[1:])
    print(json.dumps({"result": result, "elapsed_ms": (time.monotonic_ns() - start) / 1e6}))
