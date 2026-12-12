[CmdletBinding()]
param(
  [ValidateSet("Roundtrip", "Safe-Pilot", "Attended-2002", "Attended-Socket6", "Attended-Driver1", "Attended-2019", "Attended-2097", "Attended-2104", "Attended-Print", "Pilot-Lock-Status", "Restore-Released", "Activate-Development")]
  [string]$Action = "Roundtrip",
  [Parameter(Mandatory = $true)]
  [string]$PiHost,
  [string]$PiUser = "labcraft",
  [string]$SshIdentityFile = "",
  [string]$ProductionRepo = "/home/labcraft/LabCraft_printer",
  [string]$DevelopmentRepo = "/home/labcraft/LabCraft_printer-dev",
  [string]$SharedPython = "/home/labcraft/LabCraft_printer/env/bin/python",
  [string]$WorkflowConfig = "/home/labcraft/.config/LabCraft/development_workflow.json",
  [string]$ReleasedTag = "v1.3.0-rc.8",
  [string]$Port = "/dev/ttyAMA0",
  [string]$Operator = $env:USERNAME,
  [string]$FirmwareStatePath = "/home/labcraft/.local/share/LabCraft/LabCraft Printer/development-workflow/firmware-state.json",
  [string]$AttendedConfirmation = "",
  [string]$RemoteSessionRoot = "/home/labcraft/.local/share/LabCraft/LabCraft Printer/development-workflow/firmware-sessions",
  [string]$OutputRoot = "",
  [string]$RetestOf = "",
  [string]$StatusOf = "",
  [string]$CloseOf = "",
  [string]$RecoveryOf = "",
  [string[]]$CandidateCommit = @(),
  [string]$LegacyComparisonId = "",
  [string]$TimedPilotId = "",
  [string]$AppMcuId = "",
  [string]$ProductionServiceId = "",
  [string]$PressureFreshnessId = "",
  [string]$Socket6Id = "",
  [string]$Attended2019Id = "",
  [string]$Attended2097Id = "",
  [string]$AttendedPrintId = "",
  [string]$AttendedSocket6Id = "",
  [string]$AttendedDriver1Id = "",
  [int]$Driver1FrameGapEdges,
  [switch]$Driver1ThresholdSearch,
  [switch]$DualXProof,
  [switch]$NativeGantry,
  [switch]$ZProof,
  [switch]$XThresholdSearch,
  [switch]$Socket6YSweep,
  [switch]$Socket6YThresholdSearch,
  [switch]$Socket6YRepeat,
  [switch]$Socket6YFree,
  [switch]$Socket6YStartInContact,
  [switch]$Socket6Sweep,
  [switch]$Socket6DiagStop,
  [string]$Attended2002Id = "",
  [string]$Attended2104Id = "",
  [string]$PilotExpiresUtc = "",
  [string]$PilotMachineUuid = "",
  [switch]$BenchMode,
  [switch]$Execute,
  [switch]$DryRun
)

$ErrorActionPreference = "Stop"
if ($Action -in @("Safe-Pilot", "Attended-2002", "Attended-Socket6", "Attended-Driver1", "Attended-2019", "Attended-2097", "Attended-2104", "Attended-Print") -and -not $PSBoundParameters.ContainsKey("ReleasedTag")) {
  throw "Safe-Pilot requires the explicitly granted recovery release tag."
}
$wrapperClock = [Diagnostics.Stopwatch]::StartNew()
Set-StrictMode -Version Latest

$repoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$pythonCandidates = @(
  (Join-Path $repoRoot "env\Scripts\python.exe"),
  (Join-Path $repoRoot ".venv\Scripts\python.exe"),
  (Join-Path $repoRoot "venv\Scripts\python.exe")
)
$python = $pythonCandidates | Where-Object {
  Test-Path -LiteralPath $_ -PathType Leaf
} | Select-Object -First 1
if ([string]::IsNullOrWhiteSpace($python)) {
  throw "No repository-local Windows Python interpreter was found."
}

$arguments = @(
  "tools/pi_development_firmware.py",
  "--action", $Action.ToLowerInvariant(),
  "--pi-host", $PiHost,
  "--pi-user", $PiUser,
  "--production-repo", $ProductionRepo,
  "--development-repo", $DevelopmentRepo,
  "--shared-python", $SharedPython,
  "--workflow-config", $WorkflowConfig,
  "--released-tag", $ReleasedTag,
  "--port", $Port,
  "--operator", $Operator,
  "--firmware-state-path", $FirmwareStatePath,
  "--remote-session-root", $RemoteSessionRoot
)
if (-not [string]::IsNullOrWhiteSpace($OutputRoot)) {
  $arguments += @("--output-root", $OutputRoot)
}
if (-not [string]::IsNullOrWhiteSpace($SshIdentityFile)) {
  $arguments += @("--ssh-identity-file", $SshIdentityFile)
}
if ($DryRun.IsPresent) {
  $arguments += "--dry-run"
}
if ($AppMcuId) {
  $arguments += @("--app-mcu-id", $AppMcuId)
}
if ($ProductionServiceId) {
  $arguments += @("--production-service-id", $ProductionServiceId)
}
if ($PressureFreshnessId) {
  $arguments += @("--pressure-freshness-id", $PressureFreshnessId)
}
if ($Socket6Id) { $arguments += @("--socket6-id", $Socket6Id) }
if ($Attended2097Id) {
  $arguments += @("--attended-2097-id", $Attended2097Id)
}
if ($Attended2019Id) {
  $arguments += @("--attended-2019-id", $Attended2019Id)
}
if ($AttendedPrintId) { $arguments += @("--attended-print-id", $AttendedPrintId) }
if ($Socket6DiagStop) { $arguments += "--socket6-diag-stop" }
if ($Socket6YRepeat) { $arguments += "--socket6-y-repeat" }
if ($Socket6YFree) { $arguments += "--socket6-y-free" }
if ($Socket6YThresholdSearch -or $Socket6YRepeat) { $arguments += "--socket6-y-threshold-search" }
if ($Socket6YSweep -or $Socket6YThresholdSearch -or $Socket6YRepeat -or $Socket6YFree) { $arguments += "--socket6-y-sweep" }
if ($Socket6YStartInContact) { $arguments += "--socket6-y-start-in-contact" }
if ($Socket6Sweep) { $arguments += "--socket6-sweep" }
if ($PSBoundParameters.ContainsKey("Driver1FrameGapEdges")) { $arguments += @("--driver1-frame-gap-edges", "$Driver1FrameGapEdges") }
if ($AttendedDriver1Id) { $arguments += @("--attended-driver1-id", $AttendedDriver1Id) }
if ($Driver1ThresholdSearch) { $arguments += "--driver1-threshold-search" }
if ($XThresholdSearch) { $arguments += "--x-threshold-search" }
if ($DualXProof) { $arguments += "--dual-x-proof" }
if ($NativeGantry) { $arguments += "--native-gantry" }
if ($ZProof) { $arguments += "--z-proof" }
if ($AttendedSocket6Id) {
  $arguments += @("--attended-socket6-id", $AttendedSocket6Id)
}
if ($Attended2002Id) {
  $arguments += @("--attended-2002-id", $Attended2002Id)
}
if ($Attended2104Id) {
  $arguments += @("--attended-2104-id", $Attended2104Id)
}
if ($BenchMode.IsPresent) {
  $arguments += "--bench-mode"
}
if (-not [string]::IsNullOrWhiteSpace($RetestOf)) {
  $arguments += @("--retest-of", (Resolve-Path -LiteralPath $RetestOf).Path)
}
if (-not [string]::IsNullOrWhiteSpace($StatusOf)) {
  $arguments += @("--status-of", (Resolve-Path -LiteralPath $StatusOf).Path)
}
if (-not [string]::IsNullOrWhiteSpace($CloseOf)) {
  $arguments += @("--close-of", (Resolve-Path -LiteralPath $CloseOf).Path)
}
if (-not [string]::IsNullOrWhiteSpace($RecoveryOf)) {
  $arguments += @("--recovery-of", (Resolve-Path -LiteralPath $RecoveryOf).Path)
}
foreach ($revision in $CandidateCommit) {
  $arguments += @("--candidate-commit", $revision)
}
if ($PilotExpiresUtc) {
  $arguments += @("--pilot-expires-utc", $PilotExpiresUtc)
}
if ($PSBoundParameters.ContainsKey("TimedPilotId")) {
  $arguments += @("--timed-pilot-id", $TimedPilotId)
}
if ($PilotMachineUuid) {
  $arguments += @("--pilot-machine-uuid", $PilotMachineUuid)
}
if (-not [string]::IsNullOrWhiteSpace($AttendedConfirmation)) {
  $arguments += @("--attended-confirmation", $AttendedConfirmation)
}
if ($Execute.IsPresent) {
  $arguments += "--execute"
}

Push-Location $repoRoot
try {
  if ($PSBoundParameters.ContainsKey("LegacyComparisonId")) {
    if ($Action -ne "Safe-Pilot" -or -not $BenchMode -or [string]::IsNullOrWhiteSpace($LegacyComparisonId)) {
      throw "Legacy comparison requires Safe-Pilot, BenchMode and a fixed campaign UUID."
    }
    foreach ($leg in 1..3) {
      & $python @arguments --comparison-id $LegacyComparisonId --comparison-leg $leg
      if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    }
    exit 0
  }
  & $python @arguments
  exit $LASTEXITCODE
} finally {
  Pop-Location
  Write-Host ("Firmware wrapper elapsed_ms={0}" -f $wrapperClock.ElapsedMilliseconds)
}
