"""LC-001 wired-target checks and the separately authorized release-only recovery CLI."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager

RELEASE = "ff40b46ff1a3273d6996bfafda04fea0f5971feac3563eef0468a900fc08fb45"
PORT = "3-1"
SERIAL = "STM32FxSTM32"


def read_flash(size, workdir, *, devnum=None):
    with tempfile.TemporaryDirectory(dir=workdir) as temp:
        out = Path(temp) / "readback.bin"
        selection = ["--devnum", str(devnum)] if devnum is not None else []
        subprocess.run(["/usr/bin/dfu-util", "-d", ",0483:df11", "--path", PORT, "-S", SERIAL,
                        *selection, "-a", "0", "-s", f"0x08000000:{size}", "-U", str(out)], check=True, timeout=100)
        return out.read_bytes()


@contextmanager
def checking_target(permit):
    try:
        yield
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
        permit.reject_target(exc)
        raise


def enumeration(*, allow_absent=False):
    from tools.lc001_bench import rom_entries, verify_download_node
    devices = list(rom_entries())
    if not devices and allow_absent:
        return None
    if len(devices) != 1 or devices[0].name != PORT:
        raise ValueError("Expected exactly one STM32 ROM on the attended LC-001 port")
    node = devices[0]
    if ((node / "serial").read_text().strip(), (node / "bcdDevice").read_text().strip(),
            (node / "busnum").read_text().strip()) != (SERIAL, "2200", "3"):
        raise ValueError("LC-001 ROM descriptor or bus differs")
    number = int((node / "devnum").read_text().strip())
    verify_download_node(node)
    if not 1 <= number <= 127 or int((node / "devnum").read_text().strip()) != number:
        raise ValueError("Invalid or changing USB enumeration")
    return number


def before_wired_reset(permit):
    with checking_target(permit):
        existing = enumeration(allow_absent=True)
        if existing is not None and (permit.kind != "restore" or permit.previous_devnum() != existing):
            raise ValueError("Unexpected ROM device before the wired LC-001 reset")


def verify_watchdog_option(permit, number, workdir):
    """One bounded, read-only F446 option check during the original ROM visit."""
    from datetime import datetime, timezone
    from tools import hil_pilot_contract as contract

    policy = contract.watchdog_option_policy()
    select = [policy["tool"], "-d", ",0483:df11", "--path", PORT, "-S", SERIAL, "--devnum", str(number)]
    proof = dict(session=permit.session, request=permit.request, candidate=permit.digest,
                 predecessor=permit.preimage, devnum=number, policy=policy, samples=[])

    def inspect(*args):
        proof["boot"] = permit.check_watchdog_grant()
        try:
            return subprocess.run([*select, *args], check=True, timeout=5, stdout=subprocess.PIPE, text=True)
        finally:
            with checking_target(permit):
                if enumeration() != number:
                    raise ValueError("USB enumeration changed during watchdog option check")

    try:
        listing = inspect("-l").stdout
        lines = sorted(line.strip() for line in listing.splitlines() if any(
            hint in line for hint in ("alt=0,", "alt=1,", "@Option Bytes", "@Internal Flash")))
        proof["descriptors"] = lines
        with checking_target(permit):
            contract.check_option_descriptor(lines, number)
        with tempfile.TemporaryDirectory(dir=workdir) as temp:
            for i in range(policy["samples"]):
                path = Path(temp) / f"options-{i}.bin"
                inspect("-a", str(policy["alt"]), "-s", f'{policy["address"]}:{policy["size"]}', "-U", str(path))
                with path.open("rb") as source:
                    block = source.read(policy["size"] + 1)
                proof["samples"].append(block.hex())
                if len(block) != policy["size"]:
                    raise ValueError("Wrong F446 option block length")
        proof.update(sha256=hashlib.sha256(block).hexdigest(), wdg_sw=(block[0] >> 5) & 1,
                     observed_utc=datetime.now(timezone.utc).isoformat())
        contract.check_watchdog_option(proof, permit.session, proof["boot"], number, permit.digest, permit.preimage)
    except Exception as exc:
        proof["error"] = str(exc)
        raise
    finally:
        permit.record_watchdog(proof)


def admit_wired_download(permit, image):
    started = time.monotonic()
    with checking_target(permit):
        number = enumeration()
        predecessor = image.with_name(permit.preimage + ".bin").read_bytes()
        if hashlib.sha256(predecessor).hexdigest() != permit.preimage:
            raise ValueError("Pinned predecessor image changed")
        actual = read_flash(len(predecessor), image.parent.parent, devnum=number)
        digest = hashlib.sha256(actual).hexdigest()
        if digest != permit.preimage or len(actual) != len(predecessor) or enumeration() != number:
            raise ValueError("LC-001 flash readback or USB enumeration changed")
        permit.record_readback(digest, number)
    if permit.watchdog:
        verify_watchdog_option(permit, number, image.parent.parent)
        with checking_target(permit):
            if enumeration() != number:
                raise ValueError("USB device changed before watchdog admission")
    # Revocation/expiry is a separate decision from physical target loss.
    permit.admit_download(image, (SERIAL, PORT))
    print(json.dumps({"operation": "verified-pilot-readback", "bytes": len(actual), "sha256": digest,
                      "port": PORT, "devnum": number, "elapsed_ms": (time.monotonic() - started) * 1000}), flush=True)
    return {"serial": SERIAL, "usb_path": PORT, "devnum": number}


def restore(image, *, devices, verify_node, readback, admit, download):
    expected = image.read_bytes()
    if hashlib.sha256(expected).hexdigest() != RELEASE:
        raise ValueError("Recovery requires the exact v1.3.1 image")

    def target():
        found = list(devices())
        if len(found) != 1 or found[0].name != PORT or (found[0] / "serial").read_text().strip() != SERIAL:
            raise ValueError("Attended ROM target changed")
        verify_node(found[0])
        return (found[0] / "dev").read_text().strip()

    first = target()
    data = readback(len(expected))
    if data != expected or target() != first:
        raise ValueError("ROM readback or USB device number differs")
    print(json.dumps({"operation": "verified-release-readback", "bytes": len(data),
                      "sha256": RELEASE, "path": PORT, "descriptor": SERIAL, "usb_device": first}), flush=True)
    admit(image, (SERIAL, PORT))
    download(image)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--bin", required=True, type=Path)
    parser.add_argument("--timeout", choices=["20"], required=True)
    parser.add_argument("--vidpid", choices=["0483:df11"], required=True)
    parser.add_argument("--addr", choices=["0x08000000"], required=True)
    args = parser.parse_args()
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    import dfu_update
    from tools.lc001_bench import rom_entries, verify_download_node
    from tools.pi_hil_session import hil_dfu_access

    def readback(size):
        return read_flash(size, args.bin.parent.parent)

    def download(image):
        with dfu_update.BootReset() as board:
            board.set_boot_enabled(False)
            dfu_update._flash_with_dfu(image, flash_addr="0x08000000", dfu_vidpid=",0483:df11",
                                       usb_path=PORT, serial=SERIAL)
            board.pulse_reset(low_ms=200)

    if os.environ.get("LABCRAFT_LC001_BENCH") != "1":
        raise RuntimeError("Bench custody required")
    with hil_dfu_access(args.bin) as permit:
        if permit is None or not permit.strict or permit.kind != "restore" or permit.digest != RELEASE:
            raise RuntimeError("An exact, single-use release recovery permit is required")
        restore(args.bin, devices=rom_entries, verify_node=verify_download_node, readback=readback,
                admit=permit.admit_download, download=download)


if __name__ == "__main__":
    main()
