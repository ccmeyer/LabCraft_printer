"""Attended release-only DFU for the generic descriptor observed on LC-001."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

RELEASE = "ff40b46ff1a3273d6996bfafda04fea0f5971feac3563eef0468a900fc08fb45"
PORT = "3-1"
SERIAL = "STM32FxSTM32"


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
        with tempfile.TemporaryDirectory(dir=args.bin.parent.parent) as temp:
            out = Path(temp) / "readback.bin"
            subprocess.run(["/usr/bin/dfu-util", "-d", ",0483:df11", "--path", PORT, "-S", SERIAL,
                            "-a", "0", "-s", f"0x08000000:{size}", "-U", str(out)], check=True, timeout=100)
            return out.read_bytes()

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
