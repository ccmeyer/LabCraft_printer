"""Read the separate USART1 observer on the attended LC-001 Pressure image."""
from contextlib import contextmanager
import hashlib
import re
import shlex
import subprocess
import time


# A fixed, unprivileged command. Preflight ends here, before opening any tty.
INVENTORY = r"""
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
busy = subprocess.run(['fuser', str(node)], capture_output=True)
if busy.returncode != 1 or busy.stdout or busy.stderr:
    raise RuntimeError('Cannot confirm unused debug adapter')
print('CP2102', node, device, flush=True)
"""

# Keep the control fault record even if a failed pilot never reaches replay.
# Only known controller prefixes go to the observer's separate error stream.
ROUTING = r"""
def route(line, performance, diagnostics):
    prefixes = (b'[Pressure]', b'[Regulator]', b'[PReg]', b'[Home]', b'[Home ', b'[Stepper ')
    start = line.find(b'[Perf]')
    if start >= 0:
        performance.write(line[start:].rstrip(b'\r') + b'\n')
    pos = min((line.find(p) for p in prefixes if p in line), default=-1)
    if pos >= 0:
        diagnostics.write(b'LC-DIAG ' + line[pos:].rstrip(b'\r') + b'\n')
    return len(line) if start >= 0 or pos >= 0 else 0
"""

READER = ROUTING + r"""
import fcntl, select, sys, termios, time

fd = os.open(node, os.O_RDONLY | os.O_NOCTTY | os.O_NONBLOCK | os.O_NOFOLLOW)
try:
    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    if os.fstat(fd).st_rdev != device or adapter() != (node, device):
        raise RuntimeError('Debug device changed')
    saved = termios.tcgetattr(fd)
    raw = termios.tcgetattr(fd)
    raw[:6] = [0, 0, termios.CLOCAL | termios.CREAD | termios.CS8, 0, termios.B115200, termios.B115200]
    raw[6][termios.VMIN], raw[6][termios.VTIME] = 1, 0
    try:
        termios.tcsetattr(fd, termios.TCSANOW, raw)
        end = time.monotonic() + int(sys.argv[1])
        tail = b''
        remaining = 1024 * 1024
        print('READY', flush=True)
        while time.monotonic() < end:
            ready, _, _ = select.select([0, fd], [], [], 0.5)
            if 0 in ready:
                break
            if fd not in ready:
                continue
            data = os.read(fd, 4096)
            if not data:
                raise RuntimeError('Debug adapter disconnected')
            *lines, tail = (tail + data).split(b'\n')
            tail = tail[-1024:]
            for line in lines:
                remaining -= route(line, sys.stdout.buffer, sys.stderr.buffer)
                if remaining < 0:
                    raise RuntimeError('Debug export exceeded limit')
        else:
            raise RuntimeError('Debug capture expired')
    finally:
        termios.tcsetattr(fd, termios.TCSANOW, saved)
finally:
    os.close(fd)
print('CLOSED', flush=True)
"""


def command(host, key, *, seconds=None):
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9.:-]*", host):
        raise ValueError("Invalid Pi hostname")
    cmd = ["ssh", "-T", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10",
           "-o", "ServerAliveInterval=5", "-o", "ServerAliveCountMax=2"]
    if key:
        cmd.extend(["-i", str(key.resolve(strict=True))])
    source = INVENTORY
    if seconds is not None:
        if type(seconds) is not int or not 600 <= seconds <= 2700:
            raise ValueError("Invalid debug observer lifetime")
        source += READER
    return cmd + ["labcraft@" + host, "python3 -I -B -u -c " + shlex.quote(source)
                  + (f" {seconds}" if seconds is not None else "")]


@contextmanager
def capture(root, host, key, seconds):
    path = root / "pressure-performance.log"
    with path.open("xb") as log, (root / "debug-reader.stderr").open("xb") as errors:
        proc = subprocess.Popen(command(host, key, seconds=seconds), stdin=subprocess.PIPE,
                                stdout=log, stderr=errors)
        try:
            deadline = time.monotonic() + 15
            while proc.poll() is None and time.monotonic() < deadline:
                if path.read_bytes().splitlines()[1:2] == [b"READY"]:
                    break
                time.sleep(0.1)
            else:
                raise ValueError("CP2102 observer unavailable before flash. See debug-reader.stderr")
            yield path
        finally:
            proc.stdin.close()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()  # Only our own local ssh child. Remote EOF and lifetime also bound the reader.
                proc.wait(timeout=5)
                raise ValueError("Debug reader cleanup unverified")
        if proc.returncode or not path.read_bytes().endswith(b"CLOSED\n"):
            raise ValueError("Incomplete CP2102 capture. Inspect the log and release receipts")
    diagnostics = (root / "debug-reader.stderr").read_bytes()
    if any(marker in diagnostics for marker in (
            b"LC-DIAG [Regulator] fault", b"LC-DIAG [Pressure] source=", b"LC-DIAG [Home] failure latched")):
        raise ValueError("Controller fault during capture. Inspect debug-reader.stderr and release receipts")


TASKS = {"IDLE", "Tmr Svc", "LED", "LEDFade", "Orch", "MotorInit", "Heartbeat", "PRNT",
         "Wdog", "Status", "Pressure", "PRegP", "PRegR"}
# Orchestrator::createHomeWorkers allocates all five workers at the first home.
HOME_TASKS = {"HomeX", "HomeY", "HomeZ", "HomePR_P", "HomePR_R"}
INTERVALS = "loopP loopR freshP freshR dispatch ackwait statusTx statusGap pulseP pulseR phase".split()
SECTIONS = "sample target response quiet recovery admission arm".split()


def verify(path, runs, *, open_air=False, export_points=False, app_pairs=None, recorder_version=1):
    """Replay only after restoration. Missing, interrupted or mixed sessions never qualify."""
    # Select the format from the reviewed image, never the log.
    if type(recorder_version) is not int or recorder_version not in (1, 2):
        raise ValueError("Unsupported pressure recorder")
    v2 = recorder_version == 2
    if v2:
        if __package__:
            from .qualification.hil.peaks import read_windows
        else:
            from qualification.hil.peaks import read_windows
        if (any(type(r) is not int or not 0 < r < 2**32 for r in runs)
                or (open_air and (len(runs) < 3 or len(runs) % 2 == 0 or not export_points))):
            raise ValueError("Invalid v2 recorder identities or workload")
    if app_pairs is not None and (type(app_pairs) is not int or app_pairs not in (0, 200)
                                  or open_air or export_points or len(runs) != 3):
        raise ValueError("Invalid pressure app workload")
    data = path.read_bytes()
    lines = iter(data.decode("ascii").splitlines())
    if (not re.fullmatch(r"CP2102 /dev/ttyUSB\d+ \d+", next(lines, "")) or next(lines, "") != "READY"
            or not runs or len(set(runs)) != len(runs)):
        raise ValueError("Missing observer identity or repeated run")
    summaries = []
    for generation, run in enumerate(runs, 1):
        number = 0

        def take(pattern):
            nonlocal number
            row = next(lines, "")
            match = re.fullmatch(r"\[Perf\] " + str(number) + " " + pattern, row)
            if not match:
                raise ValueError(f"Incomplete or invalid pressure summary for run {run} line {number}: {row[:150]}")
            number += 1
            return match.groups()

        identity = f"id={run} generation={generation}"
        elapsed, = take(f"begin v={recorder_version} " + identity + r" ms=(\d+) flags=0")
        heap, minimum, scan, tasks, retired, words = map(int, take(
            r"memory heap=(\d+) minimum=(\d+) scan_us=(\d+) tasks=(\d+) flash_n=(\d+) flash_words=(\d+)"))
        app_work = app_pairs is not None and generation == 2
        home = (open_air and generation >= 3) or (app_pairs is not None and generation >= 2)
        expected = TASKS | HOME_TASKS if home else TASKS
        if tasks != len(expected) or not 0 < minimum <= heap or bool(retired) != bool(words):
            raise ValueError("Invalid memory inventory")
        stack = {}
        for _ in range(tasks):
            name, spare = take(r"stack (.+) words=([1-9]\d*)")
            stack[name] = int(spare)
        if set(stack) != expected:
            raise ValueError("Unexpected live task inventory")
        attempts_a, attempts_b, sent_a, sent_b = map(int, take(
            r"status attempts=(\d+),(\d+) sent=(\d+),(\d+) pending=0"))
        if v2 and ((sent_a, sent_b) != (attempts_a, attempts_b) or (app_work and not (sent_a and sent_b))):
            raise ValueError("Inconsistent status traffic")
        rejects, starts, gaps = [], [], {}
        for port in (0, 1):
            value, fired = take(fr"port={port} rejects=(\d+) starts=(\d+) holds=\d+(?:,\d+){{6}}")
            rejects.append(int(value))
            starts.append(int(fired))
        totals, tails = [], {}
        for name in INTERVALS:
            count, low, mean, high, bins = take(name + r" n=(\d+) us=(\d+),(\d+),(\d+) bins=(\d+(?:,\d+){5})")
            if sum(map(int, bins.split(","))) != int(count):
                raise ValueError("Inconsistent interval histogram")
            if app_pairs is not None or v2:
                frequencies = list(map(int, bins.split(",")))
                tails[name] = frequencies[-1]
                if v2 and name in ("phase", "pulseP", "pulseR") and (
                        any(frequencies[:4]) or bool(tails[name]) != (int(high) > 50000)
                        or (int(count) and bool(frequencies[4]) != (int(low) <= 50000))
                        or (not int(count) and int(high))):
                    raise ValueError("Invalid pulse histogram")
                if not int(low) <= int(mean) <= int(high):
                    raise ValueError("Invalid app pressure interval")
                gaps[name] = dict(n=int(count), min_us=int(low), mean_us=int(mean), max_us=int(high))
            if name in ("freshP", "freshR"):
                totals.append((int(count), int(high)))
        critical = {}
        for name in SECTIONS:
            n, low, mean, high = map(int, take("critical " + name + r" n=(\d+) us=(\d+),(\d+),(\d+)"))
            if v2 and (not low <= mean <= high or (not n and high)):
                raise ValueError("Invalid critical section timing")
            critical[name] = (n, high)
        points = []
        if export_points and open_air and generation >= 3 and generation % 2 == 1:
            # Initial SAFE, then one SAFE probe and one FULL workload per train.
            keys = "ms n0 n1 gap0_us gap1_us rejects0 rejects1 loop_ms select read recover hal".split()
            for i in range(3):
                values = take(fr"export {i} ms=(\d+) n=(\d+),(\d+) gap_us=(\d+),(\d+) rejects=(\d+),(\d+) "
                              r"valid=1 loop_ms=(\d+) select=(\d+) read=(\d+) recover=(\d+) hal=(\d+)")
                point = dict(zip(keys, map(int, values), strict=True))
                if (point["ms"] > int(elapsed)
                        or (points and any(point[k] < points[-1][k] for k in keys[:-1]))
                        or any(point[f"n{p}"] > n or point[f"gap{p}_us"] > high or point[f"rejects{p}"] > rejects[p]
                               for p, (n, high) in enumerate(totals))):
                    raise ValueError("Inconsistent pressure export snapshot")
                points.append(point)
        updates, low, mean, fraction, high = map(int, take(r"updates n=(\d+) us=(\d+),(\d+)\.(\d{3}),(\d+)"))
        if v2:
            train = open_air and generation >= 3 and generation % 2 == 1
            pairs = 10 if train else app_pairs if app_work else 0
            if app_work and (gaps["statusTx"]["n"] != sent_a + sent_b
                             or gaps["statusGap"]["n"] != sent_a + sent_b - 1):
                raise ValueError("Missing app status timing")
            if any(rejects) or any(not n for n, _ in totals) or (train and any(
                    not gaps[name]["n"] for name in ("loopP", "loopR"))):
                raise ValueError("Rejected or missing pressure samples")
            if train and any(points[-1][key] <= points[1][key] for key in ("n0", "n1")):
                raise ValueError("No pressure sampling progress during trace export")
            windows = read_windows(take, identity, pairs, starts, gaps, tails)
            if (not updates or not low * 1000 <= mean * 1000 + fraction <= high * 1000
                    or (pairs and critical["admission"][0] < 2 * pairs)):
                raise ValueError("Incomplete recorder cost evidence")
        take("end " + identity + " flags=0")
        summaries.append(dict(run_id=run, generation=generation, elapsed_ms=int(elapsed),
                              minimum_heap_bytes=minimum, scan_us=scan, stack_words=stack))
        if v2:
            summaries[-1].update(recorder_version=2, peak_windows=windows, starts=starts,
                                 intervals=gaps, rejects=rejects, update_max_us=high,
                                 attempts=[attempts_a, attempts_b], sent=[sent_a, sent_b],
                                 critical_max_us={key: timing[1] for key, timing in critical.items()})
        if app_pairs is not None:
            count = app_pairs if app_work else 0
            if starts != [count, count] or any(rejects):
                raise ValueError("Unexpected valve start count or pressure rejection")
            for metric, n in (("phase", 2 * count), ("pulseP", count), ("pulseR", count)):
                minimum_us = 25000 if metric == "phase" else 50000
                if gaps[metric]["n"] != max(0, n - 1) or (n and gaps[metric]["min_us"] < minimum_us):
                    raise ValueError(
                        f"Missing or compressed app pulse intervals for {metric} in run {run}. "
                        f"Observed {gaps[metric]['n']} intervals with minimum {gaps[metric]['min_us']} us. "
                        f"Expected {max(0, n - 1)} intervals with minimum {minimum_us if n else 0} us."
                    )
            if app_work and any(not gaps[name]["n"] for name in ("freshP", "freshR", "loopP", "loopR", "statusGap")):
                raise ValueError("Missing pressure sampling or status traffic")
            summaries[-1].update(starts=starts, intervals=gaps, rejects=rejects)
        if points:
            summaries[-1]["export"] = dict(zip(("idle", "before", "after"), points, strict=True))
    if list(lines) != ["CLOSED"]:
        raise ValueError("Unexpected extra sessions or incomplete debug capture")
    return dict(path=str(path), sha256=hashlib.sha256(data).hexdigest(), sessions=summaries)
