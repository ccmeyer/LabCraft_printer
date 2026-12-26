"""Read the separate USART1 observer on the attended LC-001 Pressure image."""
from contextlib import contextmanager
import hashlib
import re
import shlex
import subprocess
import time


# A fixed, unprivileged command. Preflight ends here, before opening any tty.
if __package__:
    from .hil_debug_adapter import ADAPTER
else:
    from hil_debug_adapter import ADAPTER

INVENTORY = ADAPTER + r"""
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
        limited = globals().get("bound_input", False)
        remaining = 1024 * 1024
        print('READY', flush=True)
        while time.monotonic() < end:
            ready, _, _ = select.select([0, fd], [], [], 0.5)
            if 0 in ready:
                if limited and (tail or fd in ready or adapter() != (node, device)):
                    raise RuntimeError('Debug adapter changed or drain incomplete')
                break
            if fd not in ready:
                continue
            data = os.read(fd, 4096)
            if not data:
                raise RuntimeError('Debug adapter disconnected')
            if limited:
                remaining -= len(data)
                if remaining < 0:
                    raise RuntimeError('Debug input exceeded limit')
            *lines, tail = (tail + data).split(b'\n')
            if limited and (len(tail) > 1024 or any(len(line) > 1024 for line in lines)):
                raise RuntimeError('Oversize debug line')
            tail = tail[-1024:]
            for line in lines:
                routed = route(line, sys.stdout.buffer, sys.stderr.buffer)
                if not limited:
                    remaining -= routed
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


class RejectedSamples(ValueError):
    """A complete recorder stream with a disqualifying sensor rejection."""

    def __init__(self, digest, sessions):
        super().__init__("Rejected or missing pressure samples")
        # The powered verifier also checks the complete timing and pulse
        # summaries against the independent 2104 trace before reporting a rejection.
        self.summaries = sessions
        self.evidence = dict(sha256=digest, sessions=[
            dict(generation=s["generation"], run_id=s["run_id"], rejects=s["rejects"],
                 max_sample_gap_us=[s["intervals"][k]["max_us"] for k in ("freshP", "freshR")],
                 first_rejection=s.get("first_rejection"),
                 **({"shutdown": s["shutdown"]} if "shutdown" in s else {}))
            for s in sessions if any(s["rejects"])
        ])


def _first_rejection(take, identity, elapsed, rejects, starts):
    # One shared slot per generation. A valid conversion can never supply a
    # select/read failure. A failed transaction cannot supply a raw word.
    values = take("reject " + identity + r" port=([01]) reason=([1-5]) ms=(\d+) timer_us=(\d+)"
                  r" raw=(\d+),(\d+) select=([01]) hal=([0-3]),(\d+) active=([01]) starts=(\d+),(\d+)")
    port, reason, ms, timer, word, previous, select, status, error, active, p, r = map(int, values)
    # PressureChannel uses a 250-count step limit and a 7000-count ceiling.
    # Without a vacuum flag only the outer refuel envelope can be checked.
    low = 240 if port == 1 and active else 1200
    # At 20 Hz the first start can be immediate. Allow the recorder's 2 ms
    # coarse-clock tolerance on subsequent 25 ms minimum start intervals.
    if (not rejects[port] or ms > elapsed or max(ms, timer, error) > 0xffffffff
            or (p + r - 1) * 25 > ms + 2
            or word > 0xffff or previous > 0x3fff or p > starts[0] or r > starts[1]
            or not r <= p <= r + 1 or (reason == 4) != bool(status)
            or (not status and (select or error)) or (status and word)
            or (reason == 5) != bool(word >> 14)
            or (reason == 1 and word >= 1200) or (reason == 2 and word <= 7000)
            or (reason == 3 and (not previous or abs(word - previous) <= 250 or not low <= word <= 7000))):
        raise ValueError("Inconsistent first pressure rejection")
    names = {1: "rail_low", 2: "rail_high", 3: "spike", 4: "acquisition", 5: "sensor_status"}
    return dict(port=port, reason=names[reason], elapsed_ms=ms, timer_us=timer,
                incoming_raw=None if status else word, previous_raw=previous,
                operation="select" if select else "read", hal_status=status, hal_error=error,
                regulating=bool(active), starts=[p, r])


def verify_app(path, runs, action, *, recorder_version, recorder_build=None):
    """Decode entry SAFE, one app session and closing SAFE under the selected workload."""
    if __package__:
        from .qualification import app_pressure_report as reference
    else:
        from qualification import app_pressure_report as reference
    pairs = {reference.STARTUP: 0, reference.SUSTAINED: reference.PAIRS}
    if action not in pairs:
        raise ValueError("Unknown app pressure workload")
    data = path if isinstance(path, bytes) else path.read_bytes()
    result = verify(data, runs, app_pairs=pairs[action], recorder_version=recorder_version,
                    recorder_build=recorder_build)
    if not isinstance(path, bytes):
        result["path"] = str(path)
    if recorder_version == 4:
        result["capture_bytes"] = len(data)
    return result


def verify(path, runs, *, open_air=False, export_points=False, app_pairs=None, recorder_version=1,
           recorder_build=None):
    """Replay only after restoration. Missing, interrupted or mixed sessions never qualify."""
    # Select the format from the reviewed image, never the log.
    if type(recorder_version) is not int or recorder_version not in (1, 2, 3, 4):
        raise ValueError("Unsupported pressure recorder")
    if recorder_version == 4:
        if __package__:
            from .hil_pilot_contract import SHUTDOWN_REVIEW_BUILD
        else:
            from hil_pilot_contract import SHUTDOWN_REVIEW_BUILD
        if recorder_build != SHUTDOWN_REVIEW_BUILD:
            raise ValueError("Missing or mismatched reviewed Pressure v4 build")
    elif recorder_build is not None:
        raise ValueError("Unexpected shutdown build for legacy recorder")
    return _decode(path, runs, open_air=open_air, export_points=export_points, app_pairs=app_pairs,
                   recorder_version=recorder_version, recorder_build=recorder_build, exit_reader=None)


def _decode(path, runs, *, open_air, export_points, app_pairs, recorder_version, recorder_build, exit_reader,
            four_wells=False, production_generation=None):
    """Shared stream grammar. Only the v5 reader supplies EXIT expectations."""
    production = production_generation is not None
    if production and (recorder_version != 5 or len(runs) != 1 or open_air or export_points or app_pairs is not None):
        raise ValueError("Expected one Production v5 session")
    if (recorder_version == 5) != (exit_reader is not None):
        raise ValueError("Missing or unexpected EXIT reader")
    if recorder_version >= 4:
        if __package__:
            from .qualification.hil.shutdown import check_sustained, check_train, read_shutdown
        else:
            from qualification.hil.shutdown import check_sustained, check_train, read_shutdown
    has_peaks = recorder_version >= 2
    if has_peaks:
        if __package__:
            from .qualification.hil.peaks import read_windows
        else:
            from qualification.hil.peaks import read_windows
        if (any(type(r) is not int or not 0 < r < 2**32 for r in runs)
                or (open_air and (len(runs) < 3 or len(runs) % 2 == 0 or not export_points))):
            raise ValueError("Invalid recorder identities or workload")
    # Only the offline array observer selects four separate tracked commands.
    # The existing public readers still accept exactly their original recipes.
    if four_wells and (recorder_version != 5 or app_pairs != 40):
        raise ValueError("Expected four tracked ten-pair commands on Pressure v5")
    if app_pairs is not None and (type(app_pairs) is not int or app_pairs not in ((40,) if four_wells else (0, 200))
                                  or open_air or export_points or len(runs) != 3):
        raise ValueError("Invalid pressure app workload")
    data = path if isinstance(path, bytes) else path.read_bytes()
    lines = iter(data.decode("ascii").splitlines())
    if not production and (not re.fullmatch(r"CP2102 /dev/ttyUSB\d+ \d+", next(lines, ""))
                           or next(lines, "") != "READY" or not runs or len(set(runs)) != len(runs)):
        raise ValueError("Missing observer identity or repeated run")
    summaries = []
    for generation, run in enumerate(runs, production_generation if production else 1):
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
        if (not production and tasks != len(expected)) or not 0 < minimum <= heap or bool(retired) != bool(words):
            raise ValueError("Invalid memory inventory")
        stack = {}
        for _ in range(tasks):
            name, spare = take(r"stack (.+) words=([1-9]\d*)")
            stack[name] = int(spare)
        if len(stack) != tasks or (not production and set(stack) != expected):
            raise ValueError("Unexpected live task inventory")
        attempts_a, attempts_b, sent_a, sent_b = map(int, take(
            r"status attempts=(\d+),(\d+) sent=(\d+),(\d+) pending=0"))
        if has_peaks and ((sent_a, sent_b) != (attempts_a, attempts_b) or (app_work and not (sent_a and sent_b))):
            raise ValueError("Inconsistent status traffic")
        rejects, starts, gaps, holds = [], [], {}, []
        for port in (0, 1):
            value, fired, denied = take(fr"port={port} rejects=(\d+) starts=(\d+) holds=(\d+(?:,\d+){{6}})")
            if production:
                holds.append(list(map(int, denied.split(","))))
            rejects.append(int(value))
            starts.append(int(fired))
        first = None
        if recorder_version >= 3 and any(rejects):
            first = _first_rejection(take, identity, int(elapsed), rejects, starts)
        totals, tails = [], {}
        for name in INTERVALS:
            count, low, mean, high, bins = take(name + r" n=(\d+) us=(\d+),(\d+),(\d+) bins=(\d+(?:,\d+){5})")
            if sum(map(int, bins.split(","))) != int(count):
                raise ValueError("Inconsistent interval histogram")
            if app_pairs is not None or has_peaks:
                frequencies = list(map(int, bins.split(",")))
                tails[name] = frequencies[-1]
                if has_peaks and not production and name in ("phase", "pulseP", "pulseR") and (
                        any(frequencies[:4]) or bool(tails[name]) != (int(high) > 50000)
                        or (int(count) and bool(frequencies[4]) != (int(low) <= 50000))
                        or (not int(count) and int(high))):
                    raise ValueError("Invalid pulse histogram")
                if not int(low) <= int(mean) <= int(high):
                    raise ValueError("Invalid app pressure interval")
                gaps[name] = dict(n=int(count), min_us=int(low), mean_us=int(mean), max_us=int(high))
                if production:
                    gaps[name]["bins"] = frequencies
            if name in ("freshP", "freshR"):
                totals.append((int(count), int(high)))
        critical = {}
        for name in SECTIONS:
            n, low, mean, high = map(int, take("critical " + name + r" n=(\d+) us=(\d+),(\d+),(\d+)"))
            if has_peaks and (not low <= mean <= high or (not n and high)):
                raise ValueError("Invalid critical section timing")
            if production and n and not ((n - 1) * low + high) // n <= mean <= ((n - 1) * high + low) // n:
                raise ValueError("Impossible critical section mean")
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
        if recorder_version >= 4:
            shutdown = read_shutdown(take, identity, int(elapsed), gaps, rejects, first, points, recorder_build)
            # Failed mux selections never enter the sample critical section.
            accepted = sum(n + 1 for n, _ in totals)
            skipped = accepted + sum(rejects) - critical["sample"][0]
            min_skips = int(bool(first) and first["operation"] == "select")
            max_skips = sum(rejects) - int(bool(first) and first["operation"] == "read")
            if not min_skips <= skipped <= max_skips:
                raise ValueError("Inconsistent Pressure v4 sample totals")
        if exit_reader is not None:
            exit_record = exit_reader(take, identity, generation, shutdown, gaps["freshR"])
        updates, low, mean, fraction, high = map(int, take(r"updates n=(\d+) us=(\d+),(\d+)\.(\d{3}),(\d+)"))
        if has_peaks:
            train = open_air and generation >= 3 and generation % 2 == 1
            pairs = 10 if train else app_pairs if app_work else 0
            if recorder_version == 5:
                # Every critical section, sensor observation and pair of
                # synchronous status attempt/result calls makes a probe update.
                sent = sent_a + sent_b
                floor = sum(n for n, _ in critical.values()) + accepted + sum(rejects) + 2 * sent
                if production:
                    floor += sum(starts) + sum(map(sum, holds))
                    floor += sum(gaps[k]["n"] for k in ("loopP", "loopR", "dispatch", "ackwait"))
                passive = not train and not app_work
                # FULL and every v5 application home the regulators. Backoff
                # records arm decisions. Neither SAFE generation may arm.
                if not production and bool(critical["arm"][0]) == passive:
                    raise ValueError("Unexpected regulator arm inventory")
                if (not floor <= updates <= 0xffffffff or gaps["statusTx"]["n"] != sent
                        or gaps["statusGap"]["n"] > max(0, sent - 1)):
                    raise ValueError("Inconsistent v5 status or observer inventory")
            if app_work and (gaps["statusTx"]["n"] != sent_a + sent_b
                             or gaps["statusGap"]["n"] != sent_a + sent_b - 1):
                raise ValueError("Missing app status timing")
            if any(not n for n, _ in totals) or (train and any(
                    not gaps[name]["n"] for name in ("loopP", "loopR"))):
                raise ValueError("Rejected or missing pressure samples")
            if train and any(points[-1][key] <= points[1][key] for key in ("n0", "n1")):
                raise ValueError("No pressure sampling progress during trace export")
            if production or (four_wells and app_work):
                # Ordinary tens leave PressurePeaks disabled. Starts and
                # intervals are still measured. Only receipts prove completion.
                take(r"peaks pairs=0 done=0 over=0,0,0")
                windows = {}
            else:
                windows = read_windows(take, identity, pairs, starts, gaps, tails)
            if recorder_version >= 4 and train:
                check_train(shutdown, points, windows, gaps)
            if recorder_version >= 4 and app_work and pairs and not four_wells:
                check_sustained(shutdown, windows, gaps)
            if (not updates or not low * 1000 <= mean * 1000 + fraction <= high * 1000
                    or (pairs and critical["admission"][0] < 2 * pairs)):
                raise ValueError("Incomplete recorder cost evidence")
        take("end " + identity + " flags=0")
        summaries.append(dict(run_id=run, generation=generation, elapsed_ms=int(elapsed),
                              minimum_heap_bytes=minimum, scan_us=scan, stack_words=stack))
        if has_peaks:
            if recorder_version >= 3:
                summaries[-1]["first_rejection"] = first
            if recorder_version >= 4:
                summaries[-1]["shutdown"] = shutdown
            if exit_reader is not None:
                summaries[-1].update(vacuum_exit=exit_record, updates=updates,
                                     critical_counts={key: v[0] for key, v in critical.items()})
            summaries[-1].update(recorder_version=recorder_version, peak_windows=windows, starts=starts,
                                 intervals=gaps, rejects=rejects, update_max_us=high,
                                 attempts=[attempts_a, attempts_b], sent=[sent_a, sent_b],
                                 critical_max_us={key: timing[1] for key, timing in critical.items()})
        if production:
            summaries[-1].update(heap_bytes=heap, retired_flash_tasks=retired, flash_words=words,
                                 holds=holds, update_min_us=low, update_mean_us=mean + fraction / 1000)
        if app_pairs is not None:
            if four_wells:
                if retired or words or not 0 < scan <= 0xffffffff or not 0 < int(elapsed) <= 0xffffffff:
                    raise ValueError("Unexpected imaging worker or invalid array scan")
                summaries[-1].update(heap_bytes=heap, retired_flash_tasks=retired)
            count = app_pairs if app_work else 0
            if starts != [count, count] or (not has_peaks and any(rejects)):
                raise ValueError("Unexpected valve start count or pressure rejection")
            for metric, n in (("phase", 2 * count), ("pulseP", count), ("pulseR", count)):
                minimum_us = 25000 if metric == "phase" else 50000
                # newTrain resets the three gap anchors before every command.
                expected_n = max(0, n - (4 if four_wells else 1))
                if gaps[metric]["n"] != expected_n or (n and gaps[metric]["min_us"] < minimum_us):
                    raise ValueError(
                        f"Missing or compressed app pulse intervals for {metric} in run {run}. "
                        f"Observed {gaps[metric]['n']} intervals with minimum {gaps[metric]['min_us']} us. "
                        f"Expected {expected_n} intervals with minimum {minimum_us if n else 0} us."
                    )
            if app_work and any(not gaps[name]["n"] for name in ("freshP", "freshR", "loopP", "loopR", "statusGap")):
                raise ValueError("Missing pressure sampling or status traffic")
            summaries[-1].update(starts=starts, intervals=gaps, rejects=rejects)
        if points:
            summaries[-1]["export"] = dict(zip(("idle", "before", "after"), points, strict=True))
    if list(lines) != ([] if production else ["CLOSED"]):
        raise ValueError("Unexpected extra sessions or incomplete debug capture")
    digest = hashlib.sha256(data).hexdigest()
    # Never promote a rejected sample. Consume through CLOSED before exposing
    # diagnostics so a truncated or mixed capture cannot masquerade as complete.
    if has_peaks and any(any(s["rejects"]) for s in summaries):
        raise RejectedSamples(digest, summaries)
    return dict(path=None if isinstance(path, bytes) else str(path), sha256=digest, sessions=summaries)
