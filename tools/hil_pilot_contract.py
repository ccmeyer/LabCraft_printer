"""Shared, offline-readable contract for the first SAFE multi-candidate pilot."""

import hashlib
import re
from datetime import datetime, timezone
from uuid import UUID, uuid5


PILOT_STAMP = re.compile(rb"(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec) [ 0-3][0-9] [0-9]{4} [0-2][0-9]:[0-5][0-9]:[0-5][0-9](?=\x00)")
PILOT_GUARD_FILES = ("FreeRTOS-interface/App.py", "tools/update_and_restart.py",
                     "FreeRTOS-interface/dfu_update.py", "tools/pi_hil_session.py")
PILOT_SAFE_SOURCES = ("firmware/Core/Src/Diagnostics.cpp", "firmware/Core/Src/Orchestrator.cpp")
LC001_MACHINE_UUID = "29e9ecec-9fed-48e4-be7d-69d8e40bdea7"
LC001_WIRED_POLICY = "lc001-wired-readback-v1"
# Immutable optimized leg of the matched LAB-84 measurement.
LC001_OPTIMIZED_SESSION = "46a905c8-38b6-47ce-9a41-5c514cfa0f01"
LC001_OPTIMIZED_REPORT_SHA = "340cdf3b86145faf5aa53ce3469a51fe5bbf18c5c9bef1eda3eae497626b5b13"


def comparison_session(campaign, leg):
    if type(leg) is not int or leg not in (1, 2, 3) or str(UUID(campaign)) != campaign:
        raise ValueError("Expected a campaign UUID and legacy roundtrip 1, 2 or 3")
    return str(uuid5(UUID(campaign), f"legacy-roundtrip-{leg}"))


def safe_boot_count(payload):
    rows = [r for r in payload["results"] if r["test_id"] == 1041]
    if len(rows) != 1 or rows[0].get("pass") is not True or rows[0]["name"] != "crash_record_retained_safe":
        raise ValueError("Missing SAFE retained MCU boot witness")
    boot = rows[0]["metrics"].get("boot")
    if type(boot) is not int or not 0 < boot <= 0xffffffff:
        raise ValueError("Invalid retained MCU boot counter")
    return boot


def pilot_build_stamp(image):
    found = PILOT_STAMP.findall(image)
    if len(found) != 1:
        raise ValueError("Pilot image must contain one unambiguous firmware build stamp")
    stamp = found[0].decode("ascii")
    # Check the numeric fields independent of the host locale.
    month = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split().index(stamp[:3]) + 1
    datetime(int(stamp[7:11]), month, int(stamp[4:6]), int(stamp[12:14]), int(stamp[15:17]), int(stamp[18:20]))
    return stamp


def pilot_images(commits, read_image, release):
    if (len(commits) != 2 or len(set(commits)) != 2
            or not all(re.fullmatch(r"[0-9a-f]{40}", item) for item in commits)):
        raise ValueError("SAFE pilot requires two distinct full candidate commit IDs")
    images = []
    stamps = {pilot_build_stamp(release)}
    for commit in commits:
        data = read_image(commit)
        stamp = pilot_build_stamp(data)
        if stamp in stamps:
            raise ValueError("The two candidates and release require distinguishable build stamps")
        stamps.add(stamp)
        images.append({"commit": commit, "sha256": hashlib.sha256(data).hexdigest(), "build_stamp": stamp})
    return images


def pilot_live_stamp(raw, expected):
    rows = [row for row in raw["results"] if row.get("test_id") == 1006]
    if len(rows) != 1:
        raise ValueError("Missing or duplicate live SAFE build result 1006")
    row = rows[0]
    metrics = row.get("metrics") or {}
    if (row.get("name") != "fw_build_info" or row.get("pass") is not True
            or metrics.get("build_epoch") != expected or metrics.get("version_len") != len(expected)):
        raise ValueError("Live SAFE build witness differs from the staged image")
    return expected


def pilot_seconds_left(expires):
    deadline = datetime.fromisoformat(str(expires).replace("Z", "+00:00"))
    if deadline.utcoffset() != timezone.utc.utcoffset(None):
        raise ValueError("Pilot expiry must be absolute UTC")
    remaining = (deadline - datetime.now(timezone.utc)).total_seconds()
    if not 600 < remaining <= 2700:
        raise ValueError("Pilot expiry must allow the 600 s recovery reserve and be within 45 minutes")
    return remaining
