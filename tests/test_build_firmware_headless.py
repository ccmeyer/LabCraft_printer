"""Exercise the real headless wrapper with a small stand-in for CubeIDE."""
import os
from pathlib import Path
import subprocess
import sys

import pytest


SCRIPT = Path(__file__).resolve().parents[1] / "firmware/scripts/build_firmware_headless.ps1"
PRODUCTION = Path("artifacts/LabCraft_firmware.bin")
DEVELOPER = Path("artifacts/developer/LabCraft_firmware_developer.bin")
PRESSURE = Path("artifacts/pressure/LabCraft_firmware_pressure.bin")
SETTINGS = Path(".settings/language.settings.xml")
ORIGINAL = b'<project env-hash="old"><language id="original"/></project>\n'
COMMON = b"fw_build_info\0pressure_recovery_trace_custom\0"
SWEEP = b"pressure_sweep_summary_s2301"
TRACE = b"trace_2104=1"
PROBE = b"pressure_session_probe"
PERF = (b"[Perf] %u exit id=\0[Perf] %u request id=\0[Perf] %u read id=\0[Perf] %u reset id=\0[Perf] %u settle id=\0[Perf] %u outcome id=\0"
        b"[Perf] %u begin v=5 \0[Perf] %u reject id=\0[Perf] %u end id="
        b"\0[Perf] %u vent id=\0[Perf] %u visit id="
        b"\0[Perf] %u peaks pairs=\0[Perf] %u peak %u id=")


@pytest.fixture
def builder(tmp_path):
    project = tmp_path / "project with spaces"
    for name in (".settings", "Core", "Middlewares", "Drivers", "artifacts"):
        (project / name).mkdir(parents=True)
    for name in (".project", ".cproject", "STM32F446ZETX_FLASH.ld", "STM32F446ZETX_RAM.ld"):
        (project / name).touch()
    (project / SETTINGS).write_bytes(ORIGINAL)
    (project / PRODUCTION).write_bytes(b"previous Production")
    cube = tmp_path / "fake cube"
    cube.mkdir()
    helper = cube / "build.py"
    helper.write_text(
        """import os, pathlib, sys
p = pathlib.Path(sys.argv[sys.argv.index('-import') + 1])
mode = os.environ['FAKE_BUILD_MODE']
settings = p / '.settings/language.settings.xml'
text = settings.read_text().replace('old', 'generated').rstrip()
settings.write_text(text.replace('original', 'edited') if mode == 'semantic' else text)
if mode == 'failure':
    sys.exit(17)
if mode == 'stale':
    sys.exit(0)
dev = 'LC_PRODUCTION_DIAGNOSTICS=0' in sys.argv
home = 'LC_PRESSURE_QUALIFICATION=2' in sys.argv
limit = next((i for i in (3, 4) if 'LC_PRESSURE_QUALIFICATION=' + str(i) in sys.argv), None)
marker = b'limit_2104=1;l_port=' + (b'1' if (limit == 3) != (mode == 'swap-limit') else b'0') if limit else b''
pressure = home or limit or 'LC_PRESSURE_QUALIFICATION=1' in sys.argv
perf = (not dev and not home and not limit) != (mode == 'swap-perf')
if dev or pressure:
    (p / '.cproject').write_text('CubeIDE persisted the command line override')
if mode == 'wrong-profile':
    dev = not dev
out = p / 'Debug/LabCraft_firmware.bin'
out.parent.mkdir(exist_ok=True)
""" + f"""summary = {PERF!r} if perf else b''
if mode == 'partial-perf':
    summary = summary.split(bytes(1))[0]
if mode == 'missing-rejection':
    summary = summary.replace(b'reject id=', b'')
if mode == 'missing-outcome':
    summary = summary.replace(b'outcome id=', b'')
if mode == 'old-recorder':
    summary = summary.replace(b'begin v=5', b'begin v=4')
if mode == 'missing-vent':
    summary = summary.replace(b'vent id=', b'')
if mode == 'missing-visit':
    summary = summary.replace(b'visit id=', b'')
if mode == 'missing-windows':
    summary = summary.split(b'[Perf] %u peak %u')[0]
image = {COMMON!r} + marker + ({SWEEP!r} if dev else b'')
image += {TRACE!r} if dev or pressure or mode == 'unexpected-trace' else b''
image += {PROBE!r} if (dev or pressure) and mode != 'ignored' or mode == 'unexpected-probe' else b''
image += b'home_2104=1' if home != (mode == 'swap-home') else b''
image += summary + (bytes(393216) if mode == 'oversize' else b'')
out.write_bytes(b'junk' if mode == 'incomplete' else image)
"""
    )
    (cube / "headless-build.bat").write_text(
        f'@echo off\n"{sys.executable}" "{helper}" %*\nexit /b %errorlevel%\n'
    )

    def run(*args, mode="cache"):
        return subprocess.run(
            ["powershell", "-ExecutionPolicy", "Bypass", "-File", str(SCRIPT),
             "-CubeIde", str(cube), "-ProjectDir", str(project), *map(str, args)],
            env={**os.environ, "TEMP": str(tmp_path), "FAKE_BUILD_MODE": mode},
            capture_output=True, text=True, timeout=60,
        )

    return project, run


@pytest.mark.parametrize("mode", ["cache", "semantic", "failure", "stale", "incomplete", "wrong-profile",
                                  "partial-perf", "old-recorder", "unexpected-probe", "unexpected-trace"])
def test_default_production_publishes_only_a_fresh_verified_build(builder, mode):
    project, run = builder
    if mode == "stale":
        (project / "Debug").mkdir()
        (project / "Debug/LabCraft_firmware.bin").write_bytes(COMMON)
    result = run(mode=mode)
    if mode in ("cache", "semantic"):
        assert result.returncode == 0, result.stdout + result.stderr
        assert (project / PRODUCTION).read_bytes() == COMMON + PERF
    else:
        assert result.returncode != 0
        if mode in ("partial-perf", "old-recorder", "unexpected-probe", "unexpected-trace"):
            assert "Linked diagnostic profile mismatch" in result.stderr
        assert (project / PRODUCTION).read_bytes() == b"previous Production"
    if mode == "semantic":
        assert 'id="edited"' in (project / SETTINGS).read_text()
    else:
        assert (project / SETTINGS).read_bytes() == ORIGINAL


def test_developer_gate_preserves_the_integration_image_and_project(builder):
    project, run = builder
    production = run()
    assert production.returncode == 0, production.stdout + production.stderr
    result = run("-DiagnosticsProfile", "Developer")
    assert result.returncode == 0, result.stdout + result.stderr
    assert (project / DEVELOPER).read_bytes() == COMMON + SWEEP + TRACE + PROBE
    assert (project / PRODUCTION).read_bytes() == COMMON + PERF
    assert (project / "Debug/LabCraft_firmware.bin").read_bytes() == COMMON + PERF
    assert (project / ".cproject").read_bytes() == b""
    for mode in ("wrong-profile", "failure"):
        assert run("-DiagnosticsProfile", "Developer", mode=mode).returncode != 0
        assert (project / DEVELOPER).read_bytes() == COMMON + SWEEP + TRACE + PROBE
        assert (project / PRODUCTION).read_bytes() == COMMON + PERF


@pytest.mark.parametrize("filename", ["LABCRAFT_FIRMWARE.BIN", "../LabCraft_firmware.bin", "nested/image.bin"])
def test_developer_rejects_reserved_or_nonlocal_filenames(builder, filename):
    project, run = builder
    result = run("-DiagnosticsProfile", "Developer", "-ArtifactFileName", filename)
    assert result.returncode != 0
    assert (project / PRODUCTION).read_bytes() == b"previous Production"
    assert not (project / DEVELOPER).exists()


def test_pressure_profile_is_isolated_and_checked_before_publication(builder):
    project, run = builder
    args = ("-DiagnosticsProfile", "Pressure")
    result = run(*args)
    assert result.returncode == 0, result.stdout + result.stderr
    for mode in ("ignored", "wrong-profile", "oversize", "failure", "swap-perf", "partial-perf", "missing-windows",
                 "missing-rejection", "old-recorder", "missing-vent", "missing-visit", "missing-outcome"):
        assert run(*args, mode=mode).returncode != 0
    for profile in ("Production", "Developer", "PressureHome", "PressureLimitPrint", "PressureLimitRefuel"):
        assert run("-DiagnosticsProfile", profile, mode="swap-perf").returncode != 0
    assert run(*args, "-ArtifactFileName", PRODUCTION.name).returncode != 0
    assert (project / PRESSURE).read_bytes() == COMMON + TRACE + PROBE + PERF
    assert (project / PRODUCTION).read_bytes() == b"previous Production"
    assert not (project / DEVELOPER).exists()
    assert (project / ".cproject").read_bytes() == b""


def test_reduced_home_profile_is_separate(builder):
    project, run = builder
    args = ("-DiagnosticsProfile", "PressureHome")
    result = run(*args)
    assert result.returncode == 0, result.stdout + result.stderr
    for profile in ("PressureHome", "Pressure", "Production"):
        assert run("-DiagnosticsProfile", profile, mode="swap-home").returncode != 0
    assert run(*args, "-ArtifactFileName", PRESSURE.name).returncode != 0
    assert run("-DiagnosticsProfile", "Pressure", "-ArtifactFileName", "LabCraft_firmware_pressure_home.bin").returncode != 0
    assert (project / PRESSURE.with_name("LabCraft_firmware_pressure_home.bin")).read_bytes() == COMMON + TRACE + PROBE + b"home_2104=1"
    assert not (project / PRESSURE).exists()
    assert (project / PRODUCTION).read_bytes() == b"previous Production"


@pytest.mark.parametrize("channel,port", [("refuel", 1), ("print", 0)])
def test_limit_profile_requires_correct_channel_and_own_path(builder, channel, port):
    project, run = builder
    args = ("-DiagnosticsProfile", "PressureLimit" + channel.title())
    result = run(*args)
    assert result.returncode == 0, result.stdout + result.stderr
    output = PRESSURE.with_name(f"LabCraft_firmware_limit_{channel}.bin")
    assert run(*args, mode="swap-limit").returncode != 0
    assert run(*args, "-ArtifactFileName", PRESSURE.name).returncode != 0
    assert run("-DiagnosticsProfile", "Pressure", "-ArtifactFileName", output.name).returncode != 0
    assert (project / output).read_bytes() == COMMON + f"limit_2104=1;l_port={port}".encode() + TRACE + PROBE
    assert not (project / PRESSURE).exists()
    assert (project / PRODUCTION).read_bytes() == b"previous Production"


def test_explicit_production_comparison_stays_external(builder, tmp_path):
    project, run = builder
    external = tmp_path / "separate comparison"
    result = run("-DiagnosticsProfile", "Production", "-ProductionBuildDirectory", external)
    assert result.returncode == 0, result.stdout + result.stderr
    assert (external / "artifacts/LabCraft_firmware_production.bin").read_bytes() == COMMON + PERF
    assert (project / PRODUCTION).read_bytes() == b"previous Production"
