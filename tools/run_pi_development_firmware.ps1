[CmdletBinding()]
param(
  [ValidateSet("Roundtrip", "Safe-Pilot", "Attended-2002", "Attended-2019", "Attended-2104", "Attended-C02", "Attended-C03", "Attended-C04", "Attended-D12", "Attended-D03", "Attended-D04", "Attended-Print", "Attended-Pickup", "Attended-Calibration", "Attended-Array", "Attended-Startup", "Attended-Sustained", "Attended-Regulators", "Pilot-Lock-Status", "Restore-Released", "Activate-Development")]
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
  [string]$RackInspection = "",
  [string[]]$CandidateCommit = @(),
  [string]$LegacyComparisonId = "",
  [string]$TimedPilotId = "",
  [string]$AppMcuId = "",
  [string]$ProductionServiceId = "",
  [string]$InhibitedPairState = "",
  [string]$C01State = "",
  [string]$AttendedC02Id = "",
  [string]$C02State = "",
  [string]$AttendedC03Id = "",
  [string]$AttendedC04Id = "",
  [string]$AttendedD12Id = "",
  [string]$AttendedD03Id = "",
  [string]$AttendedD04Id = "",
  [string]$AppState = "",
  [string]$PressureFreshnessId = "",
  [string]$Attended2019Id = "",
  [string]$AttendedPrintId = "",
  [string]$AttendedPickupId = "",
  [string]$AttendedCalibrationId = "",
  [string]$AttendedArrayId = "",
  [ValidateSet("passive","checkpoints")][string]$ArrayDiagnostics,
  [string]$AttendedStartupId = "",
  [string]$AttendedSustainedId = "",
  [string]$AttendedRegulatorsId = "",
  [string]$Attended2002Id = "",
  [string]$Attended2104Id = "",
  [ValidateRange(1,10)][int]$PressureTrains = 1,
  [switch]$ReducedHome,
  [ValidateSet("refuel","print")][string]$StagedHome,
  [string]$PilotExpiresUtc = "",
  [string]$PilotMachineUuid = "",
  [switch]$BenchMode,
  [switch]$Execute,
  [switch]$DryRun
)

$ErrorActionPreference = "Stop"
if ($Action -in @("Safe-Pilot", "Attended-2002", "Attended-2019", "Attended-2104", "Attended-C02", "Attended-C03", "Attended-C04", "Attended-D12", "Attended-D03", "Attended-D04", "Attended-Print", "Attended-Pickup", "Attended-Calibration", "Attended-Array", "Attended-Startup", "Attended-Sustained", "Attended-Regulators") -and -not $PSBoundParameters.ContainsKey("ReleasedTag")) {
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
if ($Action -in @("Attended-C03", "Attended-C04", "Attended-D12", "Attended-D03", "Attended-D04") -or $PSBoundParameters.ContainsKey("AppState") -or
    $PSBoundParameters.ContainsKey("AttendedC03Id") -or $PSBoundParameters.ContainsKey("AttendedC04Id") -or
    $PSBoundParameters.ContainsKey("AttendedD12Id") -or
    $PSBoundParameters.ContainsKey("AttendedD03Id") -or $PSBoundParameters.ContainsKey("AttendedD04Id")) {
  if ($Action -notin @("Attended-C03", "Attended-C04", "Attended-D12", "Attended-D03", "Attended-D04") -or $AppState -cnotmatch '^[0-9a-f]{64}$' -or
      -not $PSBoundParameters.ContainsKey("Operator") -or [string]::IsNullOrWhiteSpace($Operator) -or
      $C02State -or $AttendedC02Id -or $ProductionServiceId -or $C01State -or $InhibitedPairState -or
      (($Action -eq "Attended-C03") -ne [bool]$AttendedC03Id) -or
      (($Action -eq "Attended-C04") -ne [bool]$AttendedC04Id) -or
      (($Action -eq "Attended-D12") -ne [bool]$AttendedD12Id) -or
      (($Action -eq "Attended-D03") -ne [bool]$AttendedD03Id) -or
      (($Action -eq "Attended-D04") -ne [bool]$AttendedD04Id)) {
    throw "App qualification requires its own operator, session and verified predecessor."
  }
  $arguments += @("--app-state", $AppState)
  if ($AttendedC03Id) { $arguments += @("--attended-c03-id", $AttendedC03Id) }
  if ($AttendedD12Id) { $arguments += @("--attended-d12-id", $AttendedD12Id) }
  if ($AttendedD04Id) { $arguments += @("--attended-d04-id", $AttendedD04Id) }
  if ($AttendedD03Id) { $arguments += @("--attended-d03-id", $AttendedD03Id) }
  if ($AttendedC04Id) { $arguments += @("--attended-c04-id", $AttendedC04Id) }
}
if ($Action -eq "Attended-C02" -or $PSBoundParameters.ContainsKey("AttendedC02Id") -or $PSBoundParameters.ContainsKey("C02State")) {
  if ($Action -ne "Attended-C02" -or -not $AttendedC02Id -or $C02State -cnotmatch '^[0-9a-f]{64}$' -or
      -not $PSBoundParameters.ContainsKey("Operator") -or [string]::IsNullOrWhiteSpace($Operator) -or
      $ProductionServiceId -or $C01State -or $InhibitedPairState) {
    throw "C02 requires its own operator, session and verified C01 release."
  }
  $arguments += @("--attended-c02-id", $AttendedC02Id, "--c02-state", $C02State)
}
if ($PSBoundParameters.ContainsKey("C01State")) {
  if ($PSBoundParameters.ContainsKey("InhibitedPairState") -or -not $PSBoundParameters.ContainsKey("Operator") -or
      [string]::IsNullOrWhiteSpace($Operator) -or -not $ProductionServiceId -or $C01State -cnotmatch '^[0-9a-f]{64}$') {
    throw "C01 requires an exclusive passive session, fresh operator and initial released state."
  }
  $arguments += @("--c01-state", $C01State)
}
if ($PSBoundParameters.ContainsKey("InhibitedPairState")) {
  if (-not $PSBoundParameters.ContainsKey("Operator") -or [string]::IsNullOrWhiteSpace($Operator)) {
    throw "An inhibited pair requires a fresh operator."
  }
  if (-not $ProductionServiceId -or $InhibitedPairState -cnotmatch '^[0-9a-f]{64}$') {
    throw "An inhibited pair requires its own passive session and initial released state."
  }
  $arguments += @("--inhibited-pair-state", $InhibitedPairState)
}
if ($ProductionServiceId) {
  $arguments += @("--production-service-id", $ProductionServiceId)
}
if ($PressureFreshnessId) {
  $arguments += @("--pressure-freshness-id", $PressureFreshnessId)
}
if ($Attended2019Id) {
  $arguments += @("--attended-2019-id", $Attended2019Id)
}
if ($AttendedPrintId) { $arguments += @("--attended-print-id", $AttendedPrintId) }
if ($AttendedPickupId) { $arguments += @("--attended-pickup-id", $AttendedPickupId) }
if ($AttendedCalibrationId) { $arguments += @("--attended-calibration-id", $AttendedCalibrationId) }
if ($AttendedArrayId) { $arguments += @("--attended-array-id", $AttendedArrayId) }
if ($PSBoundParameters.ContainsKey("ArrayDiagnostics")) { $arguments += @("--array-diagnostics", $ArrayDiagnostics.ToLowerInvariant()) }
if ($AttendedStartupId) { $arguments += @("--attended-startup-id", $AttendedStartupId) }
if ($AttendedSustainedId) { $arguments += @("--attended-sustained-id", $AttendedSustainedId) }
if ($AttendedRegulatorsId) { $arguments += @("--attended-regulators-id", $AttendedRegulatorsId) }
if ($Attended2002Id) {
  $arguments += @("--attended-2002-id", $Attended2002Id)
}
if ($Attended2104Id) {
  $arguments += @("--attended-2104-id", $Attended2104Id)
}
if ($ReducedHome) { $arguments += "--reduced-home" }
if ($StagedHome) { $arguments += @("--staged-home",$StagedHome) }
if ($PressureTrains -ne 1) {
  $arguments += @("--pressure-trains", $PressureTrains)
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
if (-not [string]::IsNullOrWhiteSpace($RackInspection)) {
  $arguments += @("--rack-inspection", $RackInspection)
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
