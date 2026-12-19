param(
  [string]$Config = "Debug",
  [ValidateSet("Production","Developer","Pressure","PressureHome","PressureLimitRefuel","PressureLimitPrint")]
  [string]$DiagnosticsProfile = "Production"
)

$ErrorActionPreference = "Stop"
Set-StrictMode -Version Latest

$repoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
Push-Location $repoRoot
try {
  powershell -ExecutionPolicy Bypass -File firmware/scripts/run_fw_unit_tests.ps1 -Config $Config
  if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

  powershell -ExecutionPolicy Bypass -File firmware/scripts/build_firmware_headless.ps1 -Config $Config -DiagnosticsProfile $DiagnosticsProfile
  if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
  if ($DiagnosticsProfile -eq "Production") {
    & .\env\Scripts\python.exe firmware/scripts/check_firmware_resources.py
  }
  exit $LASTEXITCODE
} finally {
  Pop-Location
}
