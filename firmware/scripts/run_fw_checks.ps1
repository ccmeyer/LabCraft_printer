param(
  [string]$Config = "Debug",
  [ValidateSet("Native2209","Legacy2208")]
  [string]$HardwareProfile = "Native2209",
  [ValidateSet("Production","Developer","SixDriver","GantryTiming")]
  [string]$DiagnosticsProfile = "Production"
)

$ErrorActionPreference = "Stop"
Set-StrictMode -Version Latest

$repoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
Push-Location $repoRoot
try {
  powershell -ExecutionPolicy Bypass -File firmware/scripts/run_fw_unit_tests.ps1 -Config $Config
  if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

  powershell -ExecutionPolicy Bypass -File firmware/scripts/build_firmware_headless.ps1 -Config $Config -HardwareProfile $HardwareProfile -DiagnosticsProfile $DiagnosticsProfile
  exit $LASTEXITCODE
} finally {
  Pop-Location
}
