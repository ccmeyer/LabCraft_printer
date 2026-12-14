"""Exercise the real headless wrapper with a small stand-in for CubeIDE."""
import os
from pathlib import Path
import subprocess
import sys

import pytest


SCRIPT = Path(__file__).resolve().parents[1] / "firmware/scripts/build_firmware_headless.ps1"
PRODUCTION = Path("artifacts/LabCraft_firmware.bin")
DEVELOPER = Path("artifacts/developer/LabCraft_firmware_developer.bin")
SETTINGS = Path(".settings/language.settings.xml")
ORIGINAL = b'<project env-hash="old"><language id="original"/></project>\n'
BASE = b"fw_build_info\0pressure_recovery_trace_custom\0"
NATIVE = b"uart6=1\0sg_xyz=1\0[MotorGuard] setup=\0stage=uart6_ready\0stage=uart6_idle\0"
APP = b"[MotorGuard] application ready\0"
COMMON = BASE + NATIVE + APP
SWEEP = b"pressure_sweep_summary_s2301"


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
if dev:
    (p / '.cproject').write_text('CubeIDE persisted the command line override')
if mode == 'wrong-profile':
    dev = not dev
out = p / 'Debug/LabCraft_firmware.bin'
out.parent.mkdir(exist_ok=True)
native = ('LC_SIX_DRIVER_UART=0' not in sys.argv) != (mode == 'wrong-hardware')
leased = ('LC_LEASED_DRIVERS=1' in sys.argv) != (mode == 'wrong-lease')
timing = 'LC_GANTRY_TIMING=1' in sys.argv
repeat = ('LC_XY_HOME_REPEAT=1' in sys.argv) != (mode == 'wrong-repeat')
""" + f"""image = {BASE!r}
if native:
    image += {NATIVE!r}
    if leased:
        image += b'service_motion_ready'
        timing_marker = b'xy_home_probe' if repeat else b'xy_step_phase'
        image += b'sg_timing=1 ' + timing_marker if timing else b'pressure_session_ready'
    else:
        image += {APP!r}
out.write_bytes(b'junk' if mode == 'incomplete' else image + ({SWEEP!r} if dev else b''))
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


@pytest.mark.parametrize("mode", ["cache", "semantic", "failure", "stale", "incomplete", "wrong-profile", "wrong-hardware", "wrong-lease"])
def test_default_production_publishes_only_a_fresh_verified_build(builder, mode):
    project, run = builder
    if mode == "stale":
        (project / "Debug").mkdir()
        (project / "Debug/LabCraft_firmware.bin").write_bytes(COMMON)
    result = run(mode=mode)
    if mode in ("cache", "semantic"):
        assert result.returncode == 0, result.stdout + result.stderr
        assert (project / PRODUCTION).read_bytes() == COMMON
    else:
        assert result.returncode != 0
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
    assert (project / DEVELOPER).read_bytes() == COMMON + SWEEP
    assert (project / PRODUCTION).read_bytes() == COMMON
    assert (project / "Debug/LabCraft_firmware.bin").read_bytes() == COMMON
    assert (project / ".cproject").read_bytes() == b""
    for mode in ("wrong-profile", "failure"):
        assert run("-DiagnosticsProfile", "Developer", mode=mode).returncode != 0
        assert (project / DEVELOPER).read_bytes() == COMMON + SWEEP
        assert (project / PRODUCTION).read_bytes() == COMMON


@pytest.mark.parametrize("filename", ["LABCRAFT_FIRMWARE.BIN", "../LabCraft_firmware.bin", "nested/image.bin"])
def test_developer_rejects_reserved_or_nonlocal_filenames(builder, filename):
    project, run = builder
    result = run("-DiagnosticsProfile", "Developer", "-ArtifactFileName", filename)
    assert result.returncode != 0
    assert (project / PRODUCTION).read_bytes() == b"previous Production"
    assert not (project / DEVELOPER).exists()


def test_explicit_production_comparison_stays_external(builder, tmp_path):
    project, run = builder
    external = tmp_path / "separate comparison"
    result = run("-DiagnosticsProfile", "Production", "-ProductionBuildDirectory", external)
    assert result.returncode == 0, result.stdout + result.stderr
    assert (external / "artifacts/LabCraft_firmware_production.bin").read_bytes() == COMMON
    assert (project / PRODUCTION).read_bytes() == b"previous Production"

@pytest.mark.parametrize("profile", ["SixDriver", "GantryTiming", "GantryHome"])
def test_leased_native_builds_never_replace_or_accept_application_builds(builder, profile):
    project, run = builder
    assert run("-DiagnosticsProfile", profile).returncode == 0
    if profile != "SixDriver":
        assert run("-DiagnosticsProfile", profile, mode="wrong-repeat").returncode != 0
    assert run("-DiagnosticsProfile", profile, mode="wrong-lease").returncode != 0
    assert run("-DiagnosticsProfile", profile, "-HardwareProfile", "Legacy2208").returncode != 0
    assert (project / PRODUCTION).read_bytes() == b"previous Production"


def test_legacy_hardware_cannot_replace_default_native_build(builder):
    project, run = builder
    assert run("-HardwareProfile", "Legacy2208").returncode == 0
    legacy = project / "artifacts/developer/LabCraft_firmware_legacy2208_Production.bin"
    assert legacy.read_bytes() == BASE
    assert run("-HardwareProfile", "Legacy2208", mode="wrong-hardware").returncode != 0
    assert run("-HardwareProfile", "Legacy2208", "-ArtifactFileName", PRODUCTION.name).returncode != 0
    assert (project / PRODUCTION).read_bytes() == b"previous Production"
