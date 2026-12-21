"""CP2102 discovery and holder checks for the LC-001 bench owner.

This module is also embedded in the Windows supervisor's Pi lock trial.
Only the owner queries other processes. Neither discovery nor the reader
gets privileges or a command supplied by the request.
"""
import re
import subprocess


ADAPTER = r"""
from pathlib import Path
import os, stat, subprocess

def adapter():
    matches = []
    for tty in Path('/sys/class/tty').glob('ttyUSB[0-9]*'):
        for usb in (tty / 'device').resolve(strict=True).parents:
            if (usb / 'idVendor').exists():
                if [(usb / key).read_text().strip() for key in ('idVendor','idProduct')] == ['10c4','ea60']:
                    matches.append(tty)
                break
    if len(matches) != 1:
        raise RuntimeError('Expected exactly one CP2102 debug adapter')
    tty, = matches
    node = Path('/dev') / tty.name
    device = os.makedev(*map(int, (tty / 'dev').read_text().split(':')))
    info = node.lstat()
    if not stat.S_ISCHR(info.st_mode) or info.st_rdev != device or not os.access(node, os.R_OK):
        raise RuntimeError('Debug adapter unavailable')
    return node, device

node, device = adapter()
"""

# Use exactly the reader's primary group, supplementary groups, Python and
# no-new-privileges boundary for both preflight and live discovery.
BENCH_ADAPTER = ADAPTER + r"""
import grp
if os.geteuid() != 1000 or os.getegid() != grp.getgrnam('labcraft-hil').gr_gid:
    raise RuntimeError('Wrong CP2102 observer identity')
print('CP2102', node, device, flush=True)
"""


def observer_command(python, program):
    return ["/usr/bin/setpriv", "--no-new-privs", "--", python, "-I", "-B", "-u", "-c", program]


def adapter_node(header):
    match = re.fullmatch(r"CP2102 (/dev/ttyUSB[0-9]{1,3}) [1-9][0-9]{0,19}", header)
    if not match:
        raise ValueError("Invalid CP2102 inventory")
    return match[1]


def verify_debug_probe(trial, commit):
    probe = trial.get("inhibited_observer")
    if isinstance(probe, dict) and "error" in probe:
        raise ValueError(f"CP2102 preflight refused: {probe['error']}")
    if (not isinstance(probe, dict) or probe.get("commit") != commit
            or not isinstance(probe.get("adapter"), str)):
        raise ValueError("Missing CP2102 preflight for this revision")
    adapter_node(probe["adapter"])
    return probe["adapter"]


def _probe_command(command):
    try:
        return subprocess.run(command, stdin=subprocess.DEVNULL, capture_output=True, timeout=3)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ValueError("CP2102 inventory unavailable or timed out") from exc


def check_debug_holder(header, *, reader_pid=None):
    # Same UID with the restricted bench GID cannot inspect all /proc FDs.
    # Fixed executable and one validated tty path. No shell, options or I/O.
    node = adapter_node(header)
    result = _probe_command(["/usr/bin/sudo", "-n", "/usr/bin/fuser", node])
    if reader_pid is None:
        ok = result.returncode == 1 and not result.stdout and not result.stderr
    else:
        # With one read-only holder, fuser emits the PID on stdout and
        # the device label on stderr. Any other text is a failed scan.
        ok = (type(reader_pid) is int and reader_pid > 0 and result.returncode == 0
              and result.stdout.strip() == str(reader_pid).encode()
              and result.stderr.strip() == (node + ":").encode())
    if not ok:
        raise ValueError(f"CP2102 holder check failed for {node} (exit {result.returncode}, "
                         f"stdout {len(result.stdout)} bytes, stderr {len(result.stderr)} bytes)")


def probe_debug_adapter(python):
    def discover():
        response = _probe_command(observer_command(python, BENCH_ADAPTER))
        if response.returncode or response.stderr or not response.stdout.endswith(b"\n"):
            raise ValueError("CP2102 discovery failed under the bench reader identity")
        header = response.stdout[:-1].decode("ascii")
        adapter_node(header)
        return header

    header = discover()
    check_debug_holder(header)
    if discover() != header:
        raise ValueError("CP2102 changed during holder check")
    return header
